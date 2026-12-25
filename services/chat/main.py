"""Family chat service (Phase 1 foundation).

Owns household chat rooms, messages, reactions, read markers, and polls.
Internal-secret protected; the gateway is the trusted caller.

Design notes:
- Family-chat data is separate from Beloved/private-chat data.
- Roles come from Jarvis family roles supplied by the gateway (X-Family-Role).
- Parents (father/mother) are admins in family rooms.
- Children are members; they cannot remove parents or delete family rooms.
- Guests are restricted to rooms they are invited to.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import unquote

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import event, func, or_
from sqlmodel import Session, SQLModel, col, create_engine, select

from services.chat import files, guests, talk_shape
from services.chat.importer import ImportedRoom, import_room
from services.chat.models import ChatChange, ChatFile, Message, Poll, PollOption, PollVote, Reaction, Room, RoomMember, utcnow
from services.common.chat_files import TOO_LARGE, declared_size, max_bytes, max_mb
from services.common.logging_utils import redact_access_log
from services.common.secrets import secret_matches
from services.common.sqlite import add_missing_columns, apply_sqlite_pragmas

log = logging.getLogger("chat")
logging.basicConfig(level=logging.INFO)
redact_access_log()

INTERNAL_SECRET = os.getenv("INTERNAL_SECRET", "")
CHAT_DATABASE_URL = os.getenv("CHAT_DATABASE_URL", "")
if not CHAT_DATABASE_URL:
    raise RuntimeError(
        "CHAT_DATABASE_URL is not set. Set CHAT_DATABASE_URL (e.g. sqlite:////data/chat.db) "
        "in the environment / docker-compose configuration."
    )

# SQLite connect args only for sqlite URLs.
_connect_args: dict[str, Any] = {}
if CHAT_DATABASE_URL.startswith("sqlite"):
    _connect_args = {"check_same_thread": False}

engine = create_engine(CHAT_DATABASE_URL, connect_args=_connect_args)
if CHAT_DATABASE_URL.startswith("sqlite"):
    apply_sqlite_pragmas(engine)


def _init_db() -> None:
    SQLModel.metadata.create_all(engine)
    add_missing_columns(engine, SQLModel.metadata)
    talk_shape.number_old_messages(engine)


@event.listens_for(Message, "before_insert")
@event.listens_for(ChatChange, "before_insert")
def _give_number(_mapper: Any, _connection: Any, row: Any) -> None:
    if row.number is None:
        row.number = talk_shape.next_number()


def get_session():
    with Session(engine) as session:
        yield session


def require_internal_secret(x_internal_secret: str = Header(default="")) -> None:
    if not INTERNAL_SECRET:
        raise HTTPException(status_code=503, detail="INTERNAL_SECRET is not configured")
    if not secret_matches(x_internal_secret, INTERNAL_SECRET):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _require_user(x_user_id: str) -> str:
    user = (x_user_id or "").strip().lower()
    if not user:
        raise HTTPException(status_code=400, detail="X-User-Id header is required")
    return user


def _norm_role(family_role: str) -> str:
    role = (family_role or "").strip().lower()
    if not role:
        raise HTTPException(status_code=400, detail="X-Family-Role header is required")
    return role


def _is_parent_family_role(family_role: str) -> bool:
    return family_role in {"father", "mother", "parent", "admin"}


def _is_child_family_role(family_role: str) -> bool:
    return family_role in {"child", "teen"}


def _is_guest_family_role(family_role: str) -> bool:
    return family_role == "guest"


def _membership_role_for_family_role(family_role: str) -> str:
    if _is_guest_family_role(family_role):
        return "guest"
    if _is_parent_family_role(family_role):
        return "admin"
    # children/teens/adult_child/other default to member
    return "member"


def _room_or_404(session: Session, room_id: str) -> Room:
    room = session.get(Room, room_id)
    if not room or room.archived_at is not None:
        raise HTTPException(status_code=404, detail="Room not found")
    return room


def _active_member(session: Session, room_id: str, username: str) -> RoomMember | None:
    stmt = select(RoomMember).where(
        RoomMember.room_id == room_id,
        RoomMember.username == username,
        col(RoomMember.removed_at).is_(None),
    )
    return session.exec(stmt).first()


def _require_member(session: Session, room_id: str, username: str) -> RoomMember:
    member = _active_member(session, room_id, username)
    if not member:
        raise HTTPException(status_code=403, detail="Not a member of this room")
    return member


def _active_members(session: Session, room_id: str) -> list[RoomMember]:
    stmt = select(RoomMember).where(RoomMember.room_id == room_id, col(RoomMember.removed_at).is_(None))
    return list(session.exec(stmt).all())


def _serialize_member(m: RoomMember) -> dict[str, Any]:
    return {
        "username": m.username,
        "role": m.role,
        "family_role": m.family_role,
        "added_by": m.added_by,
        "joined_at": m.joined_at.isoformat(),
        "last_read_message_id": m.last_read_message_id,
    }


def _serialize_room(session: Session, room: Room, *, viewer: str | None = None) -> dict[str, Any]:
    members = _active_members(session, room.id)
    called = guests.names(session, {m.username for m in members})
    last_msg = session.exec(
        select(Message)
        .where(Message.room_id == room.id, col(Message.deleted_at).is_(None))
        .order_by(col(Message.created_at).desc(), col(Message.id).desc())
        .limit(1)
    ).first()
    unread = 0
    if viewer:
        me = _active_member(session, room.id, viewer)
        if me and me.last_read_message_id:
            # Count messages after last_read_message_id by created_at of that message.
            anchor = session.get(Message, me.last_read_message_id)
            if anchor:
                unread = session.exec(
                    select(func.count()).select_from(Message).where(
                        Message.room_id == room.id,
                        col(Message.deleted_at).is_(None),
                        Message.sender != viewer,
                        or_(
                            col(Message.created_at) > anchor.created_at,
                            (col(Message.created_at) == anchor.created_at) & (col(Message.id) > anchor.id),
                        ),
                    )
                ).one()
            else:
                unread = session.exec(
                    select(func.count()).select_from(Message).where(
                        Message.room_id == room.id,
                        col(Message.deleted_at).is_(None),
                        Message.sender != viewer,
                    )
                ).one()
        elif me:
            unread = session.exec(
                select(func.count()).select_from(Message).where(
                    Message.room_id == room.id,
                    col(Message.deleted_at).is_(None),
                    Message.sender != viewer,
                )
            ).one()
    return {
        "id": room.id,
        "kind": room.kind,
        "name": room.name,
        "created_by": room.created_by,
        "created_at": room.created_at.isoformat(),
        "updated_at": room.updated_at.isoformat(),
        "archived_at": room.archived_at.isoformat() if room.archived_at else None,
        "meta": room.meta or {},
        "members": [
            {**_serialize_member(m), **({"display_name": called[m.username]} if m.username in called else {})} for m in members
        ],
        "last_message": _serialize_message(last_msg) if last_msg else None,
        "unread_count": int(unread or 0),
    }


def _serialize_reactions(session: Session, message_id: str) -> list[dict[str, Any]]:
    rows = session.exec(select(Reaction).where(Reaction.message_id == message_id).order_by(col(Reaction.created_at))).all()
    grouped: dict[str, dict[str, Any]] = {}
    for r in rows:
        g = grouped.setdefault(r.emoji, {"emoji": r.emoji, "count": 0, "users": []})
        g["count"] += 1
        g["users"].append(r.username)
    return list(grouped.values())


def _like_pattern(query: str) -> str:
    """Build a LIKE pattern for a literal user query (wildcards escaped)."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _searchable_room_ids(session: Session, username: str) -> list[str]:
    """Non-archived room ids the user is an active member of (search must never cross this)."""
    stmt = (
        select(RoomMember.room_id)
        .join(Room, Room.id == RoomMember.room_id)
        .where(
            RoomMember.username == username,
            col(RoomMember.removed_at).is_(None),
            col(Room.archived_at).is_(None),
        )
    )
    return list(session.exec(stmt).all())


def _search_messages(
    session: Session,
    *,
    username: str,
    query: str,
    room_id: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Search non-deleted message bodies in rooms the caller belongs to."""
    q = (query or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="Search query is required")

    room_ids = _searchable_room_ids(session, username)
    if room_id is not None:
        _room_or_404(session, room_id)
        _require_member(session, room_id, username)
        room_ids = [room_id]
    if not room_ids:
        return {"query": q, "results": [], "count": 0}

    pattern = _like_pattern(q)
    stmt = (
        select(Message)
        .where(
            Message.room_id.in_(room_ids),
            col(Message.deleted_at).is_(None),
            col(Message.body).like(pattern, escape="\\"),
        )
        .order_by(col(Message.created_at).desc(), col(Message.id).desc())
        .limit(limit)
    )
    rows = list(session.exec(stmt).all())

    room_names: dict[str, str] = {}
    for rid in {m.room_id for m in rows}:
        room = session.get(Room, rid)
        room_names[rid] = (room.name if room else "") or ""

    return {
        "query": q,
        "count": len(rows),
        "results": [
            {
                "room_id": m.room_id,
                "room_name": room_names.get(m.room_id, ""),
                "message": _serialize_message(m, session=session),
            }
            for m in rows
        ],
    }


def _serialize_message(msg: Message | None, *, session: Session | None = None) -> dict[str, Any] | None:
    if not msg:
        return None
    body = msg.body
    if msg.deleted_at is not None:
        body = ""
    meta = msg.meta or {}
    # An old Talk file that has not been brought over yet: say so, rather than an empty bubble.
    if msg.deleted_at is None and meta.get("talk_file") and not meta.get("attachments") and not body:
        body = "This picture, recording or file is not in the family chat yet."
    guest_name = guests.names(session, {msg.sender}).get(msg.sender) if session is not None else None
    out = {
        "id": msg.id,
        "room_id": msg.room_id,
        "sender": msg.sender,
        **({"sender_name": guest_name} if guest_name else {}),
        "kind": msg.kind,
        "body": body,
        "language": msg.language,
        "reply_to_id": msg.reply_to_id,
        "created_at": msg.created_at.isoformat(),
        "edited_at": msg.edited_at.isoformat() if msg.edited_at else None,
        "deleted_at": msg.deleted_at.isoformat() if msg.deleted_at else None,
        "deleted_by": msg.deleted_by,
        "pinned_at": msg.pinned_at.isoformat() if msg.pinned_at else None,
        "pinned_by": msg.pinned_by,
        "meta": msg.meta or {},
    }
    if session is not None:
        out["reactions"] = _serialize_reactions(session, msg.id)
    return out


# --- Live updates (simple in-process fanout) ---------------------------------

class RoomHub:
    def __init__(self) -> None:
        self._rooms: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()
        self._bells: dict[str, asyncio.Future[None]] = {}

    def bell(self, room_id: str) -> asyncio.Future[None]:
        """Rings once, with the next thing that happens in this room."""
        bell = self._bells.get(room_id)
        if bell is None or bell.done():
            bell = self._bells[room_id] = asyncio.get_running_loop().create_future()
        return bell

    async def connect(self, room_id: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._rooms.setdefault(room_id, set()).add(ws)

    async def disconnect(self, room_id: str, ws: WebSocket) -> None:
        async with self._lock:
            conns = self._rooms.get(room_id)
            if not conns:
                return
            conns.discard(ws)
            if not conns:
                self._rooms.pop(room_id, None)

    async def broadcast(self, room_id: str, payload: dict[str, Any]) -> None:
        bell = self._bells.pop(room_id, None)
        if bell is not None and not bell.done():
            bell.set_result(None)
        async with self._lock:
            conns = list(self._rooms.get(room_id, set()))
        stale: list[WebSocket] = []
        for ws in conns:
            try:
                await ws.send_text(json.dumps(payload, default=str))
            except Exception:
                stale.append(ws)
        for ws in stale:
            await self.disconnect(room_id, ws)


hub = RoomHub()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _init_db()
    log.info("chat service ready (db=%s)", CHAT_DATABASE_URL)
    yield


app = FastAPI(title="SharedLLM Chat Service", version="0.1.0", lifespan=lifespan)


# --- Schemas ----------------------------------------------------------------

class MemberInput(BaseModel):
    username: str
    family_role: str = "other"


class CreateRoomRequest(BaseModel):
    kind: str = Field(pattern="^(dm|group)$")
    name: str = ""
    members: list[MemberInput] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class SendMessageRequest(BaseModel):
    kind: str = "text"
    body: str = ""
    # Language of the message (ISO 639-1 code, e.g. "en", "es", "fr")
    language: str | None = None
    reply_to_id: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    client_id: str | None = None


class EditMessageRequest(BaseModel):
    body: str


class ReactionRequest(BaseModel):
    emoji: str


class ReadRequest(BaseModel):
    message_id: str


class CreatePollRequest(BaseModel):
    question: str
    options: list[str]
    message_body: str | None = None


class VoteRequest(BaseModel):
    option_id: int


# --- Helpers for role enforcement -------------------------------------------

def _enforce_group_membership_rules(
    *,
    creator: str,
    creator_family_role: str,
    members: list[tuple[str, str, str]],
) -> None:
    """Validate group creation/member set.

    members: list of (username, family_role, membership_role)
    """
    if _is_guest_family_role(creator_family_role):
        raise HTTPException(status_code=403, detail="Guests cannot create group rooms")

    by_name = {u: (fr, mr) for u, fr, mr in members}
    # Ensure creator is present.
    if creator not in by_name:
        raise HTTPException(status_code=400, detail="Creator must be included in members")

    has_child = any(_is_child_family_role(fr) for _, fr, _ in members)
    has_parent_admin = any(_is_parent_family_role(fr) and mr == "admin" for _, fr, mr in members)
    if has_child and not has_parent_admin:
        raise HTTPException(
            status_code=400,
            detail="A group that includes a child must include a parent admin",
        )

    # Parents must be admins.
    for _username, family_role, membership_role in members:
        if _is_parent_family_role(family_role) and membership_role != "admin":
            raise HTTPException(status_code=400, detail="Parent members must be admins")


def _ensure_room_has_parent_admin(session: Session, room_id: str) -> None:
    members = _active_members(session, room_id)
    if any(m.role == "admin" and _is_parent_family_role(m.family_role) for m in members):
        return
    # If there are no active members left, room is effectively empty; allow.
    if not members:
        return
    raise HTTPException(status_code=400, detail="Room must retain at least one parent admin")


# --- Routes -----------------------------------------------------------------

@app.get("/health")
def health():
    return {"status": "ok", "service": "chat"}


app.include_router(guests.parents)
app.include_router(guests.guest_side)
app.include_router(talk_shape.router, dependencies=[Depends(require_internal_secret)])


@app.get("/info")
def info():
    return {
        "service": "chat",
        "version": "0.1.0",
        "phase": "phase-1-foundation",
        "features": [
            "rooms", "members", "messages", "search", "reactions", "read_markers", "polls", "websocket",
        ],
    }


@app.post("/import/room", dependencies=[Depends(require_internal_secret)])
def import_talk_room(payload: ImportedRoom, session: Session = Depends(get_session)):
    """One room copied over from Nextcloud Talk. Copying it again adds only what is missing."""
    if not payload.members:
        raise HTTPException(status_code=400, detail="A room needs at least one member")
    return import_room(session, payload, _membership_role_for_family_role)


@app.get("/import/files/pending", dependencies=[Depends(require_internal_secret)])
def import_files_pending(session: Session = Depends(get_session)):
    """Imported Talk messages whose file is not in the chat yet, for the gateway's second step.

    Numbers and ids only; never the file's bytes or a member's text.
    """
    stored = {row.message_id for row in
              session.exec(select(ChatFile).where(col(ChatFile.deleted_at).is_(None)))}
    tokens = {room.id: str((room.meta or {}).get("talk_token") or "")
              for room in session.exec(select(Room).where(col(Room.meta).is_not(None)))}
    out: list[dict[str, Any]] = []
    for msg in session.exec(select(Message).where(col(Message.meta).is_not(None), col(Message.deleted_at).is_(None))):
        meta = msg.meta or {}
        if "talk_file" not in meta or msg.id in stored:
            continue
        talk_file = meta.get("talk_file") or {}
        out.append({
            "room_id": msg.room_id,
            "room_token": tokens.get(msg.room_id, ""),
            "message_id": msg.id,
            "sender": msg.sender,
            "talk_file": {k: talk_file.get(k) for k in ("id", "name", "mimetype", "size", "path")
                          if talk_file.get(k) is not None},
        })
    return {"files": out}


@app.post("/import/files", dependencies=[Depends(require_internal_secret)])
async def import_file(
    request: Request,
    room_id: str = Query(...),
    message_id: str = Query(...),
    session: Session = Depends(get_session),
    x_file_name: str = Header(default=""),
):
    """Store one old Talk file, read by the gateway as a room member, and hang it on its message.

    The bytes are the body, streamed as they come (services/chat/files.py counts the limits).
    The message keeps its own id; the file is linked to it and shown like a file sent today.
    No broadcast: bringing history over is not a new message, so nobody is pinged.
    """
    _room_or_404(session, room_id)
    msg = session.get(Message, message_id)
    if msg is None or msg.room_id != room_id or msg.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Message not found")
    meta = msg.meta or {}
    if "talk_file" not in meta:
        raise HTTPException(status_code=400, detail="This message has no old Talk file")
    already = session.exec(
        select(ChatFile).where(col(ChatFile.message_id) == message_id, col(ChatFile.deleted_at).is_(None))
    ).first()
    if already is not None:
        raise HTTPException(status_code=409, detail="This file is already in the chat")
    if declared_size(request.headers.get("content-length")) > max_bytes():
        raise HTTPException(status_code=413, detail=TOO_LARGE.format(mb=max_mb()))
    where = files.store()
    talk_file = meta.get("talk_file") or {}
    name = files.clean_name(unquote(x_file_name) or str(talk_file.get("name") or "file"))
    content_type = files.clean_type(request.headers.get("content-type", ""), name)
    file_id = str(uuid.uuid4())
    path = f"{where.folder}/{room_id}/{files.stored_name(file_id, name)}"
    preview_path = ""
    # Nothing is held in the database while the bytes travel.
    session.commit()
    spool, size, digest = await files.receive(request.stream())
    try:
        await files.save(where, path, spool, size, content_type)
        small = await asyncio.to_thread(files.preview, spool) if content_type.startswith("image/") else None
    finally:
        spool.close()
    if small:
        preview_path = f"{where.folder}/{room_id}/previews/{file_id}.jpg"
        try:
            await files.save(where, preview_path, io.BytesIO(small), len(small), "image/jpeg")
        except HTTPException:
            preview_path = ""  # the picture itself is there, so it is shown instead

    attachment = {"file_id": file_id, "name": name, "type": content_type, "size": size, "preview": bool(preview_path)}
    # Hang the file on the message it belongs to and show it like one sent today.
    msg.meta = {**meta, "attachments": [attachment]}
    session.add(msg)
    session.add(ChatFile(
        id=file_id, room_id=room_id, message_id=message_id, sender=msg.sender, name=name,
        content_type=content_type, size=size, sha256=digest, path=path, preview_path=preview_path,
        created_at=utcnow(),
    ))
    session.commit()
    return attachment


@app.post("/rooms", dependencies=[Depends(require_internal_secret)])
def create_room(
    payload: CreateRoomRequest,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    x_family_role: str = Header(default=""),
):
    creator = _require_user(x_user_id)
    creator_role = _norm_role(x_family_role)

    if _is_guest_family_role(creator_role):
        raise HTTPException(status_code=403, detail="Guests cannot create rooms")

    now = utcnow()
    room_id = str(uuid.uuid4())

    # Normalize members (include creator).
    raw_members: list[MemberInput] = list(payload.members or [])
    seen: set[str] = set()
    members: list[tuple[str, str, str]] = []
    def add_member(username: str, family_role: str) -> None:
        u = (username or "").strip().lower()
        fr = _norm_role(family_role)
        if not u or u in seen:
            return
        seen.add(u)
        members.append((u, fr, _membership_role_for_family_role(fr)))

    add_member(creator, creator_role)
    for m in raw_members:
        add_member(m.username, m.family_role)

    guests.check_members(session, creator_role, [(name, role) for name, role, _membership in members], payload.kind)
    if payload.kind == "dm":
        if len(members) != 2:
            raise HTTPException(status_code=400, detail="DM rooms must have exactly 2 members")
        # Reuse existing DM between same two users.
        usernames = sorted([m[0] for m in members])
        dm_candidates = session.exec(select(Room).where(Room.kind == "dm", col(Room.archived_at).is_(None))).all()
        for cand in dm_candidates:
            cand_members = sorted([m.username for m in _active_members(session, cand.id)])
            if cand_members == usernames:
                return _serialize_room(session, cand, viewer=creator)
        room_name = payload.name.strip()
    else:
        if len(members) < 2:
            raise HTTPException(status_code=400, detail="Group rooms must have at least 2 members")
        _enforce_group_membership_rules(creator=creator, creator_family_role=creator_role, members=members)
        room_name = payload.name.strip()
        if not room_name:
            raise HTTPException(status_code=400, detail="Group rooms must have a name")

    room = Room(
        id=room_id,
        kind=payload.kind,
        name=room_name,
        created_by=creator,
        created_at=now,
        updated_at=now,
        meta=payload.meta or {},
    )
    session.add(room)
    for username, family_role, membership_role in members:
        session.add(RoomMember(
            room_id=room_id,
            username=username,
            role=membership_role,
            family_role=family_role,
            added_by=creator,
            joined_at=now,
        ))
    session.commit()
    session.refresh(room)
    return _serialize_room(session, room, viewer=creator)


@app.get("/rooms", dependencies=[Depends(require_internal_secret)])
def list_rooms(
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    stmt = (
        select(Room)
        .join(RoomMember, RoomMember.room_id == Room.id)
        .where(
            RoomMember.username == user,
            col(RoomMember.removed_at).is_(None),
            col(Room.archived_at).is_(None),
        )
        .order_by(col(Room.updated_at).desc())
    )
    rooms = list(session.exec(stmt).all())
    # Deduplicate (shouldn't happen, but be safe)
    seen: set[str] = set()
    out = []
    for room in rooms:
        if room.id in seen:
            continue
        seen.add(room.id)
        out.append(_serialize_room(session, room, viewer=user))
    return {"rooms": out}

@app.get("/rooms/{room_id}", dependencies=[Depends(require_internal_secret)])
def get_room(
    room_id: str,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    room = _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    return _serialize_room(session, room, viewer=user)


@app.post("/rooms/{room_id}/members", dependencies=[Depends(require_internal_secret)])
def add_member(
    room_id: str,
    payload: MemberInput,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    x_family_role: str = Header(default=""),
):
    actor = _require_user(x_user_id)
    actor_family_role = _norm_role(x_family_role)
    room = _room_or_404(session, room_id)
    actor_member = _require_member(session, room_id, actor)

    if room.kind == "dm":
        raise HTTPException(status_code=400, detail="Cannot add members to a direct message")
    if actor_member.role != "admin":
        raise HTTPException(status_code=403, detail="Only room admins can add members")
    if _is_guest_family_role(actor_family_role):
        raise HTTPException(status_code=403, detail="Guests cannot add members")

    username = (payload.username or "").strip().lower()
    if not username:
        raise HTTPException(status_code=400, detail="username is required")
    new_family_role = _norm_role(payload.family_role)
    guests.check_members(session, actor_family_role, [(username, new_family_role)], room.kind)
    new_role = _membership_role_for_family_role(new_family_role)

    if _is_parent_family_role(new_family_role) and new_role != "admin":
        raise HTTPException(status_code=400, detail="Parent members must be admins")

    if _is_child_family_role(new_family_role):
        _ensure_room_has_parent_admin(session, room_id)

    # Check both active and soft-deleted rows so re-adding a previously removed
    # member reactivates the existing row instead of violating uq_chat_room_member.
    existing = session.exec(
        select(RoomMember).where(
            RoomMember.room_id == room_id,
            RoomMember.username == username,
        )
    ).first()
    now = utcnow()
    if existing and existing.removed_at is None:
        return _serialize_member(existing)
    if existing is not None:
        existing.removed_at = None
        existing.role = new_role
        existing.family_role = new_family_role
        existing.added_by = actor
        existing.joined_at = now
        session.add(existing)
    else:
        session.add(RoomMember(
            room_id=room_id,
            username=username,
            role=new_role,
            family_role=new_family_role,
            added_by=actor,
            joined_at=now,
        ))
    room.updated_at = now
    session.add(room)
    session.commit()
    m = _active_member(session, room_id, username)
    assert m is not None
    return _serialize_member(m)


@app.delete("/rooms/{room_id}/members/{username}", dependencies=[Depends(require_internal_secret)])
def remove_member(
    room_id: str,
    username: str,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    x_family_role: str = Header(default=""),
):
    actor = _require_user(x_user_id)
    actor_family_role = _norm_role(x_family_role)
    username = (username or "").strip().lower()
    room = _room_or_404(session, room_id)
    if room.kind == "dm":
        raise HTTPException(status_code=400, detail="Cannot remove members from a direct message")
    actor_member = _require_member(session, room_id, actor)
    target = _active_member(session, room_id, username)
    if not target:
        raise HTTPException(status_code=404, detail="Member not found")

    # Self-leave is allowed for non-parents; parents can leave only if another parent admin remains.
    is_self = actor == username
    if not is_self:
        if actor_member.role != "admin":
            raise HTTPException(status_code=403, detail="Only room admins can remove other members")
        if _is_guest_family_role(actor_family_role):
            raise HTTPException(status_code=403, detail="Guests cannot remove members")
        # Children cannot remove parents.
        if _is_parent_family_role(target.family_role) and not _is_parent_family_role(actor_family_role):
            raise HTTPException(status_code=403, detail="Children cannot remove parents")

    # Never allow removing the last parent admin from a group that still has children / non-empty.
    if target.role == "admin" and _is_parent_family_role(target.family_role):
        # simulate removal
        remaining_admins = [
            m for m in _active_members(session, room_id)
            if m.username != username and m.role == "admin" and _is_parent_family_role(m.family_role)
        ]
        remaining = [m for m in _active_members(session, room_id) if m.username != username]
        if remaining and not remaining_admins:
            raise HTTPException(status_code=400, detail="Room must retain at least one parent admin")

    target.removed_at = utcnow()
    session.add(target)
    room.updated_at = utcnow()
    session.add(room)
    session.commit()
    return {"status": "ok"}


@app.get("/rooms/{room_id}/messages", dependencies=[Depends(require_internal_secret)])
def list_messages(
    room_id: str,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    before: str | None = Query(default=None),
):
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    _require_member(session, room_id, user)

    stmt = select(Message).where(Message.room_id == room_id)
    if before:
        anchor = session.get(Message, before)
        if anchor and anchor.room_id == room_id:
            stmt = stmt.where(
                or_(
                    col(Message.created_at) < anchor.created_at,
                    (col(Message.created_at) == anchor.created_at) & (col(Message.id) < anchor.id),
                )
            )
    stmt = stmt.order_by(col(Message.created_at).desc(), col(Message.id).desc()).limit(limit)
    rows = list(session.exec(stmt).all())
    rows.reverse()
    return {
        "room_id": room_id,
        "messages": [_serialize_message(m, session=session) for m in rows],
    }


@app.post("/rooms/{room_id}/messages", dependencies=[Depends(require_internal_secret)])
async def send_message(
    room_id: str,
    payload: SendMessageRequest,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    room = _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    return await post_message(session, room, user, payload)


async def post_message(session: Session, room: Room, user: str, payload: SendMessageRequest) -> dict[str, Any]:
    """Write a message. Whether ``user`` may write here is decided before."""
    room_id = room.id
    body = (payload.body or "").strip()
    kind = (payload.kind or "text").strip() or "text"
    if kind == "text" and not body and not (payload.meta or {}).get("attachments"):
        raise HTTPException(status_code=400, detail="Message body is required")
    if payload.reply_to_id:
        reply_to = session.get(Message, payload.reply_to_id)
        if not reply_to or reply_to.room_id != room_id:
            raise HTTPException(status_code=400, detail="reply_to_id is invalid for this room")

    now = utcnow()
    msg = Message(
        id=str(uuid.uuid4()),
        room_id=room_id,
        sender=user,
        kind=kind,
        body=payload.body or "",
        language=payload.language,
        reply_to_id=payload.reply_to_id,
        created_at=now,
        meta=payload.meta or {},
    )
    if payload.client_id:
        msg.meta = {**(msg.meta or {}), "client_id": payload.client_id}
    session.add(msg)
    room.updated_at = now
    session.add(room)
    session.commit()
    session.refresh(msg)
    out = _serialize_message(msg, session=session)
    await hub.broadcast(room_id, {"type": "message.created", "room_id": room_id, "message": out})
    return out or {}


@app.post("/rooms/{room_id}/files", dependencies=[Depends(require_internal_secret)])
async def send_file(
    room_id: str,
    request: Request,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    x_file_name: str = Header(default=""),
    x_caption: str = Header(default=""),
):
    """Send a picture, a recording or a file: the bytes are the body, the names come percent-encoded."""
    user = _require_user(x_user_id)
    room = _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    if declared_size(request.headers.get("content-length")) > max_bytes():
        raise HTTPException(status_code=413, detail=TOO_LARGE.format(mb=max_mb()))
    where = files.store()
    name = files.clean_name(unquote(x_file_name))
    content_type = files.clean_type(request.headers.get("content-type", ""), name)
    file_id = str(uuid.uuid4())
    path = f"{where.folder}/{room_id}/{files.stored_name(file_id, name)}"
    preview_path = ""
    # Nothing is held in the database while the bytes travel.
    session.commit()

    spool, size, digest = await files.receive(request.stream())
    try:
        await files.save(where, path, spool, size, content_type)
        small = await asyncio.to_thread(files.preview, spool) if content_type.startswith("image/") else None
    finally:
        spool.close()
    if small:
        preview_path = f"{where.folder}/{room_id}/previews/{file_id}.jpg"
        try:
            await files.save(where, preview_path, io.BytesIO(small), len(small), "image/jpeg")
        except HTTPException:
            preview_path = ""  # the picture itself is there, so it is shown instead

    # A long upload: the person may have left the room, or it may be gone.
    session.expire_all()
    if not _active_member(session, room_id, user):
        await files.remove(where, path, preview_path)
        raise HTTPException(status_code=403, detail="Not a member of this room")
    now = utcnow()
    attachment = {"file_id": file_id, "name": name, "type": content_type, "size": size, "preview": bool(preview_path)}
    msg = Message(
        id=str(uuid.uuid4()), room_id=room_id, sender=user, kind=files.message_kind(content_type),
        body=unquote(x_caption).strip()[:4000], created_at=now, meta={"attachments": [attachment]},
    )
    session.add(msg)
    session.add(ChatFile(
        id=file_id, room_id=room_id, message_id=msg.id, sender=user, name=name, content_type=content_type,
        size=size, sha256=digest, path=path, preview_path=preview_path, created_at=now,
    ))
    room.updated_at = now
    session.add(room)
    session.commit()
    session.refresh(msg)
    out = _serialize_message(msg, session=session)
    await hub.broadcast(room_id, {"type": "message.created", "room_id": room_id, "message": out})
    return out


@app.get("/rooms/{room_id}/files/{file_id}", dependencies=[Depends(require_internal_secret)])
async def get_file(
    room_id: str,
    file_id: str,
    preview: bool = False,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    byte_range: str | None = Header(default=None, alias="Range"),
):
    """A file of this room, for its members. Everybody else is not told whether it exists."""
    user = _require_user(x_user_id)
    row = session.get(ChatFile, file_id)
    if row is None or row.room_id != room_id or row.deleted_at is not None or not _active_member(session, room_id, user):
        raise HTTPException(status_code=404, detail="File not found")
    return await stored_file(session, row, preview, byte_range)


async def stored_file(session: Session, row: ChatFile, preview: bool, byte_range: str | None) -> StreamingResponse:
    """The bytes of a stored file, passed on as they come in. Who may have it is decided before."""
    small = preview and bool(row.preview_path)
    path, headers = (
        (row.preview_path, files.download_headers("preview.jpg", "image/jpeg"))
        if small else (row.path, files.download_headers(row.name, row.content_type))
    )
    session.commit()  # not held while the file is being read
    resp = await files.open_file(files.store(), path, byte_range)
    headers["Accept-Ranges"] = "bytes"
    for name in ("Content-Length", "Content-Range"):
        if name in resp.headers:
            headers[name] = resp.headers[name]
    return StreamingResponse(files.pieces(resp), status_code=resp.status, headers=headers)


def _forget_files(session: Session, message_ids: list[str]) -> list[str]:
    """Mark the files of these messages as deleted; returns where they are stored."""
    rows = session.exec(
        select(ChatFile).where(col(ChatFile.message_id).in_(message_ids), col(ChatFile.deleted_at).is_(None))
    ).all() if message_ids else []
    for row in rows:
        row.deleted_at = utcnow()
        session.add(row)
    return [path for row in rows for path in (row.path, row.preview_path) if path]


async def _remove_stored(paths: list[str]) -> None:
    if paths:
        await files.remove(files.store(), *paths)


@app.patch("/rooms/{room_id}/messages/{message_id}", dependencies=[Depends(require_internal_secret)])
async def edit_message(
    room_id: str,
    message_id: str,
    payload: EditMessageRequest,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    msg = session.get(Message, message_id)
    if not msg or msg.room_id != room_id:
        raise HTTPException(status_code=404, detail="Message not found")
    if msg.sender != user:
        raise HTTPException(status_code=403, detail="Only the sender can edit this message")
    if msg.deleted_at is not None:
        raise HTTPException(status_code=400, detail="Cannot edit a deleted message")
    body = (payload.body or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="Message body is required")
    msg.body = payload.body
    msg.edited_at = utcnow()
    session.add(msg)
    talk_shape.note_change(session, room_id, msg.id)
    session.commit()
    session.refresh(msg)
    out = _serialize_message(msg, session=session)
    await hub.broadcast(room_id, {"type": "message.updated", "room_id": room_id, "message": out})
    return out


@app.delete("/rooms/{room_id}/messages/{message_id}", dependencies=[Depends(require_internal_secret)])
async def delete_message(
    room_id: str,
    message_id: str,
    background: BackgroundTasks,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    x_family_role: str = Header(default=""),
):
    user = _require_user(x_user_id)
    family_role = _norm_role(x_family_role)
    room = _room_or_404(session, room_id)
    msg = session.get(Message, message_id)
    if not msg or msg.room_id != room_id:
        _require_member(session, room_id, user)
        raise HTTPException(status_code=404, detail="Message not found")
    out, stored = await erase_message(session, room, msg, user, family_role)
    if stored:
        background.add_task(_remove_stored, stored)
    return {"status": "ok", **({"message": out} if out else {})}


async def erase_message(
    session: Session, room: Room, msg: Message, user: str, family_role: str
) -> tuple[dict[str, Any] | None, list[str]]:
    """Take a message back; also returns where its files are stored, to be removed after the answer."""
    member = _require_member(session, room.id, user)
    if msg.deleted_at is not None:
        return None, []
    is_author = msg.sender == user
    is_admin = member.role == "admin" and _is_parent_family_role(family_role)
    if not is_author and not is_admin:
        raise HTTPException(status_code=403, detail="Only the sender or a parent admin can delete this message")
    # Children cannot delete messages in a way that bypasses moderation policy beyond their own; author is fine.
    msg.deleted_at = utcnow()
    msg.deleted_by = user
    msg.body = ""
    if (msg.meta or {}).get("attachments"):
        msg.meta = {key: value for key, value in msg.meta.items() if key != "attachments"}
    session.add(msg)
    stored = _forget_files(session, [msg.id])
    talk_shape.note_change(session, room.id, msg.id)
    session.commit()
    out = _serialize_message(msg, session=session)
    await hub.broadcast(room.id, {"type": "message.deleted", "room_id": room.id, "message": out})
    return out, stored


@app.get("/rooms/{room_id}/search", dependencies=[Depends(require_internal_secret)])
def search_room_messages(
    room_id: str,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    q: str = Query(default=""),
    limit: int = Query(default=25, ge=1, le=200),
):
    user = _require_user(x_user_id)
    return _search_messages(session, username=user, query=q, room_id=room_id, limit=limit)


@app.get("/search", dependencies=[Depends(require_internal_secret)])
def search_messages(
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
    q: str = Query(default=""),
    limit: int = Query(default=25, ge=1, le=200),
):
    user = _require_user(x_user_id)
    return _search_messages(session, username=user, query=q, limit=limit)


@app.post("/rooms/{room_id}/messages/{message_id}/reactions", dependencies=[Depends(require_internal_secret)])
async def add_reaction(
    room_id: str,
    message_id: str,
    payload: ReactionRequest,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    msg = session.get(Message, message_id)
    if not msg or msg.room_id != room_id or msg.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Message not found")
    emoji = (payload.emoji or "").strip()
    if not emoji or len(emoji) > 32:
        raise HTTPException(status_code=400, detail="emoji is required")

    existing = session.exec(
        select(Reaction).where(
            Reaction.message_id == message_id,
            Reaction.username == user,
            Reaction.emoji == emoji,
        )
    ).first()
    if not existing:
        session.add(Reaction(message_id=message_id, room_id=room_id, username=user, emoji=emoji, created_at=utcnow()))
        talk_shape.note_change(session, room_id, message_id)
        session.commit()
    reactions = _serialize_reactions(session, message_id)
    await hub.broadcast(room_id, {"type": "reaction.updated", "room_id": room_id, "message_id": message_id, "reactions": reactions})
    return {"message_id": message_id, "reactions": reactions}


@app.delete("/rooms/{room_id}/messages/{message_id}/reactions", dependencies=[Depends(require_internal_secret)])
async def remove_reaction(
    room_id: str,
    message_id: str,
    emoji: str = Query(...),
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    row = session.exec(
        select(Reaction).where(
            Reaction.message_id == message_id,
            Reaction.username == user,
            Reaction.emoji == emoji,
        )
    ).first()
    if row:
        session.delete(row)
        talk_shape.note_change(session, room_id, message_id)
        session.commit()
    reactions = _serialize_reactions(session, message_id)
    await hub.broadcast(room_id, {"type": "reaction.updated", "room_id": room_id, "message_id": message_id, "reactions": reactions})
    return {"message_id": message_id, "reactions": reactions}


@app.post("/rooms/{room_id}/read", dependencies=[Depends(require_internal_secret)])
def mark_read(
    room_id: str,
    payload: ReadRequest,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    member = _require_member(session, room_id, user)
    msg = session.get(Message, payload.message_id)
    if not msg or msg.room_id != room_id:
        raise HTTPException(status_code=400, detail="message_id is invalid for this room")
    member.last_read_message_id = msg.id
    session.add(member)
    session.commit()
    return {"status": "ok", "room_id": room_id, "username": user, "last_read_message_id": msg.id}


@app.post("/rooms/{room_id}/polls", dependencies=[Depends(require_internal_secret)])
async def create_poll(
    room_id: str,
    payload: CreatePollRequest,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    room = _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    question = (payload.question or "").strip()
    options = [(o or "").strip() for o in (payload.options or []) if (o or "").strip()]
    if not question:
        raise HTTPException(status_code=400, detail="question is required")
    if len(options) < 2:
        raise HTTPException(status_code=400, detail="At least 2 options are required")
    now = utcnow()
    msg = Message(
        id=str(uuid.uuid4()),
        room_id=room_id,
        sender=user,
        kind="poll",
        body=question,
        created_at=now,
        meta={"poll": True},
    )
    session.add(msg)
    poll = Poll(id=str(uuid.uuid4()), room_id=room_id, message_id=msg.id, question=question, created_by=user, created_at=now)
    session.add(poll)
    for idx, label in enumerate(options):
        session.add(PollOption(poll_id=poll.id, label=label, position=idx))
    room.updated_at = now
    session.add(room)
    session.commit()
    session.refresh(poll)
    session.refresh(msg)
    out = get_poll(room_id, poll.id, session=session, x_user_id=x_user_id)
    await hub.broadcast(
        room_id,
        {"type": "message.created", "room_id": room_id, "message": _serialize_message(msg, session=session), "poll": out},
    )
    return out


@app.get("/rooms/{room_id}/polls/{poll_id}", dependencies=[Depends(require_internal_secret)])
def get_poll(
    room_id: str,
    poll_id: str,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    poll = session.get(Poll, poll_id)
    if not poll or poll.room_id != room_id:
        raise HTTPException(status_code=404, detail="Poll not found")
    options = list(session.exec(select(PollOption).where(PollOption.poll_id == poll_id).order_by(col(PollOption.position)) ).all())
    votes = list(session.exec(select(PollVote).where(PollVote.poll_id == poll_id)).all())
    counts: dict[int, int] = {}
    my_votes: list[int] = []
    for v in votes:
        counts[v.option_id] = counts.get(v.option_id, 0) + 1
        if v.username == user:
            my_votes.append(v.option_id)
    return {
        "id": poll.id,
        "room_id": poll.room_id,
        "message_id": poll.message_id,
        "question": poll.question,
        "created_by": poll.created_by,
        "created_at": poll.created_at.isoformat(),
        "closed_at": poll.closed_at.isoformat() if poll.closed_at else None,
        "options": [
            {"id": o.id, "label": o.label, "position": o.position, "votes": counts.get(o.id or -1, 0)}
            for o in options
        ],
        "my_votes": my_votes,
    }


@app.post("/rooms/{room_id}/polls/{poll_id}/vote", dependencies=[Depends(require_internal_secret)])
async def vote_poll(
    room_id: str,
    poll_id: str,
    payload: VoteRequest,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    _require_member(session, room_id, user)
    poll = session.get(Poll, poll_id)
    if not poll or poll.room_id != room_id:
        raise HTTPException(status_code=404, detail="Poll not found")
    if poll.closed_at is not None:
        raise HTTPException(status_code=400, detail="Poll is closed")
    option = session.get(PollOption, payload.option_id)
    if not option or option.poll_id != poll_id:
        raise HTTPException(status_code=400, detail="Invalid option")
    existing = session.exec(
        select(PollVote).where(PollVote.poll_id == poll_id, PollVote.username == user, PollVote.option_id == payload.option_id)
    ).first()
    if not existing:
        session.add(PollVote(poll_id=poll_id, option_id=payload.option_id, username=user, created_at=utcnow()))
        session.commit()
    out = get_poll(room_id, poll_id, session=session, x_user_id=x_user_id)
    await hub.broadcast(room_id, {"type": "poll.updated", "room_id": room_id, "poll": out})
    return out


@app.get("/rooms/{room_id}/messages/{message_id}", dependencies=[Depends(require_internal_secret)])
def get_message(
    room_id: str,
    message_id: str,
    session: Session = Depends(get_session),
    x_user_id: str = Header(default=""),
):
    """Return a single message in a room the caller belongs to."""
    user = _require_user(x_user_id)
    _room_or_404(session, room_id)
    _require_member(session, room_id, user)

    msg = session.get(Message, message_id)
    if not msg or msg.room_id != room_id:
        raise HTTPException(status_code=404, detail="Message not found")
    return _serialize_message(msg, session=session)


@app.post("/internal/users/{username}/purge", dependencies=[Depends(require_internal_secret)])
def purge_user(username: str, background: BackgroundTasks, session: Session = Depends(get_session)):
    """Remove a user's memberships and anonymize their messages (account deletion hook)."""
    username = (username or "").strip().lower()
    members = list(session.exec(select(RoomMember).where(RoomMember.username == username)).all())
    for m in members:
        session.delete(m)
    # Soft-delete messages authored by user; keep room history shape but remove body.
    msgs = list(session.exec(select(Message).where(Message.sender == username, col(Message.deleted_at).is_(None))).all())
    now = utcnow()
    for msg in msgs:
        msg.body = ""
        msg.deleted_at = now
        msg.deleted_by = "system"
        msg.meta = {**{key: value for key, value in (msg.meta or {}).items() if key != "attachments"}, "purged_user": True}
        session.add(msg)
    gone = _forget_files(session, [msg.id for msg in msgs])
    if gone:
        background.add_task(_remove_stored, gone)
    reactions = list(session.exec(select(Reaction).where(Reaction.username == username)).all())
    for r in reactions:
        session.delete(r)
    votes = list(session.exec(select(PollVote).where(PollVote.username == username)).all())
    for v in votes:
        session.delete(v)
    session.commit()
    return {"status": "ok", "username": username, "memberships_removed": len(members), "messages_redacted": len(msgs)}


@app.websocket("/ws/rooms/{room_id}")
async def room_ws(websocket: WebSocket, room_id: str):
    # Internal WS: prefers X-Internal-Secret header (fallback ?secret=).
    user = (websocket.headers.get("x-user-id") or websocket.query_params.get("user") or "").strip().lower()
    secret = websocket.headers.get("x-internal-secret") or websocket.query_params.get("secret") or ""
    if not INTERNAL_SECRET or not secret_matches(secret, INTERNAL_SECRET):
        await websocket.close(code=4401)
        return
    if not user:
        await websocket.close(code=4400)
        return
    # membership check
    with Session(engine) as session:
        room = session.get(Room, room_id)
        if not room or room.archived_at is not None:
            await websocket.close(code=4404)
            return
        if not _active_member(session, room_id, user):
            await websocket.close(code=4403)
            return
    await hub.connect(room_id, websocket)
    try:
        while True:
            # Keepalive / ignore client messages for now.
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(room_id, websocket)
