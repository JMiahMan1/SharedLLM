"""Workspace chats: a conversation with Jarvis that lives in a workspace tab.

A turn streams as events (``step``, ``thinking``, ``text``, ``tool_call``,
``tool_result``, ``waiting``, ``mission``, ``done``, ``error``) and is stored as typed parts
in the shape OpenCode keeps a message in, so the tab can replay a finished turn
exactly as it watched it happen. The conversation so far is sent back to the
model on each turn, which is what lets a person answer Jarvis after a task.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

#: How much of the conversation is replayed to the model each turn.
HISTORY_MESSAGES = 12
HISTORY_CHARS = 12_000


#: A tool part becomes one memory line of at most this many characters.
TOOL_NOTE_CHARS = 200


def _tool_note(part: dict[str, Any]) -> str:
    """One compact line saying a tool ran and what it found.

    Follow-up turns otherwise forget which files were read or edited and what
    the tests said, because every tool part used to be stripped from history.
    """
    name = str(part.get("name") or part.get("tool") or "tool").strip()
    raw = part.get("output")
    if raw is None:
        raw = part.get("input")
    summary = " ".join(str(raw or "").split())
    if not summary:
        summary = str(part.get("status") or "done")
    note = f"[used {name}: {summary}]"
    return note if len(note) <= TOOL_NOTE_CHARS else note[: TOOL_NOTE_CHARS - 4] + "...]"


def history_from(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The chat so far as model messages: what was asked and what was answered.

    Thinking stays in the transcript for the person. Tool output is replaced by
    a one-line observation (``[used <tool>: <summary>]``) so follow-ups remember
    the work without replaying a whole file read or test log. Newest kept when
    the replay must be cut.
    """
    out: list[dict[str, str]] = []
    for message in messages[-HISTORY_MESSAGES:]:
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        parts = [p for p in message.get("parts", []) if isinstance(p, dict)]
        text = "\n".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
        notes: list[str] = []
        if role == "assistant":
            notes = [_tool_note(p) for p in parts if p.get("type") == "tool"]
        content = "\n".join(part for part in [text, *notes] if part)
        if content:
            out.append({"role": role, "content": content})
    while out and sum(len(m["content"]) for m in out) > HISTORY_CHARS:
        out.pop(0)
    return out


@dataclass
class RunningTurn:
    """A turn being answered. It lives in the gateway, not in the page that asked."""
    task: asyncio.Task | None = None
    #: The last ``waiting`` event while it waits in line for the model.
    waiting: dict[str, Any] | None = None
    began: float = field(default_factory=time.monotonic)

    def as_dict(self) -> dict[str, Any]:
        seconds = int(time.monotonic() - self.began)
        return {"seconds": seconds, "waiting": {**self.waiting, "seconds": seconds} if self.waiting else None}


#: The turns being answered now, by chat. One gateway process serves them all.
RUNNING: dict[str, RunningTurn] = {}


async def stop_turn(chat_id: str) -> bool:
    """Stop this chat's turn and wait until what it has so far is stored."""
    turn = RUNNING.get(chat_id)
    if turn is None or turn.task is None or turn.task.done():
        return False
    turn.task.cancel()
    await asyncio.wait([turn.task], timeout=15)
    return True


def before_the_last_question(messages: list[dict[str, Any]], question: str) -> list[dict[str, Any]] | None:
    """The chat before its last question, if that is ``question``; None when it is another one."""
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            parts = messages[index].get("parts", [])
            text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text")
            return messages[:index] if text.strip() == question.strip() else None
    return None


class TurnTranscript:
    """Folds a turn's streamed events into the parts that are stored for it."""

    def __init__(self) -> None:
        self.parts: list[dict[str, Any]] = []
        self._tools: dict[str, dict[str, Any]] = {}

    def add(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "thinking":
            last = self.parts[-1] if self.parts else None
            if last and last["type"] == "reasoning" and last.get("step") == event.get("step"):
                last["text"] += event.get("text", "")
            else:
                self.parts.append({"type": "reasoning", "text": event.get("text", ""), "step": event.get("step")})
        elif kind == "tool_call":
            if event.get("preamble"):
                self.parts.append({"type": "text", "text": event["preamble"], "step": event.get("step")})
            tool = {"type": "tool", "id": event.get("id"), "name": event.get("name"),
                    "input": event.get("input") or {}, "status": "running"}
            self._tools[str(event.get("id"))] = tool
            self.parts.append(tool)
        elif kind == "tool_result":
            tool = self._tools.get(str(event.get("id")))
            if tool is not None:
                output = event.get("output", "")
                tool["output"] = output
                tool["status"] = "error" if str(output).startswith(("Sorry, I couldn't", "Sorry, I encountered")) else "done"
        elif kind == "mission":
            self.parts.append({"type": "mission", "mission_id": event.get("mission_id"), "status": "queued"})

    def finish(self, answer: str | None, *, status: str = "done", error: str | None = None) -> list[dict[str, Any]]:
        """The stored parts: the final answer is authoritative over streamed text."""
        for tool in self._tools.values():
            if tool["status"] == "running":
                tool["status"] = "aborted" if status == "aborted" else "error"
        parts = [p for p in self.parts]
        if answer:
            parts.append({"type": "text", "text": answer})
        if error:
            parts.append({"type": "error", "text": error})
        return parts


async def identity_chat(
    method: str,
    path: str,
    *,
    identity_url: str,
    auth_header: str | None,
    json: dict | None = None,
    params: dict | None = None,
) -> tuple[int, Any]:
    """Call identity's per-user chat store as the caller (their own chats only)."""
    from services.gateway.main import shared_http_client

    async with shared_http_client() as client:
        resp = await client.request(
            method,
            f"{identity_url}/api/users/me/workspace-chats{path}",
            json=json,
            params=params,
            headers={"Authorization": auth_header} if auth_header else {},
            timeout=aiohttp.ClientTimeout(total=15.0),
        )
        try:
            body = await resp.json(content_type=None)
        except Exception:
            body = {"detail": await resp.text()}
        return resp.status, body
