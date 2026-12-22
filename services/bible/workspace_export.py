"""Export study sessions out of Jarvis into a family workspace.

A reader's study material lives in this service's database, which is private
to Jarvis and invisible in a text editor. A household that wants to diff,
review or version their own study material can opt in to a workspace export:
the same sessions are written as plain, machine-readable files into one of
their workspaces, where git already gives them history, review and rollback.

What is exported, and why each file is its own shape:

* ``study/journal/<session>.md`` - one Markdown file per study session, so a
  person reads it as a journal and git diffs it as prose.
* ``memory/sets/<set>.json`` - the verse-memory sets, one JSON file per set,
  because they are program data (levels, due dates) rather than prose.
* ``quiz/results.json`` - the finished Bible games, in one list, because they
  are only ever read as a history.
* ``study/index.json`` - the manifest naming every file this export wrote and
  which session it came from.

Nothing is exported unless an operator names a workspace: the export never
guesses a destination, and a household that has not opted in gets a visible
note saying which setting is missing rather than a silent no-op.
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import aiohttp
from sqlmodel import Session, select

from services.bible.models import GameScore, MemoryVerse, StudySession, StudySessionTurn

#: The Identity setting naming the workspace study material is exported to.
#: An empty value means "this household has not opted in"; there is no default
#: workspace, because writing a person's study journal somewhere they did not
#: choose is exactly the surprise this feature must not cause.
WORKSPACE_EXPORT_SETTING = "bible_workspace_export_workspace"

#: How many workspace requests the export makes before giving up. A session
#: export writes a handful of small text files; more than this means something
#: is wrong with the destination and continuing would only pile up failures.
MAX_FILES = 200

WRITE_TIMEOUT_SECONDS = 30.0


class WorkspaceExportError(Exception):
    """The export was asked for but could not be completed."""


class WorkspaceUnavailable(WorkspaceExportError):
    """No workspace is configured, or it cannot be reached."""


@dataclass
class ExportedFile:
    relative_path: str
    content: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "bytes": len(self.content.encode("utf-8")),
        }


@dataclass
class ExportResult:
    """What one export run wrote, and what it deliberately left out."""

    workspace_id: str
    files: list[ExportedFile] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "workspace_id": self.workspace_id,
            "count": len(self.files),
            "files": [item.as_dict() for item in self.files],
            "skipped": self.skipped,
        }


def _slug(value: str, *, fallback: str = "untitled") -> str:
    """A filesystem-safe name that keeps the words a person recognises."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip()).strip("-._")
    return (cleaned or fallback)[:80]


def _memory_filename(set_id: str) -> str:
    # A memory set with no set id is the reader's unsorted pile; ``unsorted``
    # says that plainly instead of writing ``.json`` with an empty stem.
    return f"memory/sets/{_slug(set_id, fallback='unsorted')}.json"


def _session_filename(row: StudySession) -> str:
    label = row.title or row.reference or f"session-{row.id}"
    return f"study/journal/{int(row.id or 0):04d}-{_slug(label)}.md"


def _turn_references(raw: str) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _journal_markdown(row: StudySession, turns: list[StudySessionTurn]) -> str:
    lines = [f"# {row.title or row.reference or f'Session {row.id}'}", ""]
    if row.reference:
        lines.append(f"- Reference: {row.reference}")
    if row.version:
        detail = row.version
        if row.edition:
            detail = f"{detail} ({row.edition})"
        lines.append(f"- Translation: {detail}")
    if row.created_at:
        lines.append(f"- Started: {row.created_at.isoformat()}")
    if row.updated_at:
        lines.append(f"- Last studied: {row.updated_at.isoformat()}")
    lines.append("")
    if not turns:
        lines.extend(["No questions have been asked in this session yet.", ""])
    for index, turn in enumerate(turns, start=1):
        lines.append(f"## {index}. {turn.question or 'Question'}")
        lines.append("")
        if turn.answer:
            lines.append(turn.answer.strip())
            lines.append("")
        references = _turn_references(turn.references)
        if references:
            lines.append(f"References: {', '.join(references)}")
            lines.append("")
        if turn.created_at:
            lines.append(f"<sub>{turn.created_at.isoformat()}</sub>")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _memory_set_payload(set_id: str, verses: list[MemoryVerse]) -> str:
    payload = {
        "set_id": set_id,
        "count": len(verses),
        "verses": [
            {
                "ref": verse.ref,
                "osis": verse.osis,
                "chapter": verse.chapter,
                "verse_start": verse.verse_start,
                "verse_end": verse.verse_end,
                "version": verse.version_code,
                "level": verse.level,
                "due_on": verse.due_on,
                "reviews": verse.reviews,
                "lapses": verse.lapses,
                "last_score": verse.last_score,
            }
            for verse in verses
        ],
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def _quiz_payload(scores: list[GameScore]) -> str:
    payload = {
        "count": len(scores),
        "results": [
            {
                "mode": score.mode,
                "day": score.day,
                "version": score.version_code,
                "correct": score.correct,
                "total": score.total,
                "counted": score.counted,
                "duration_ms": score.duration_ms,
                "played_at": score.created_at.isoformat() if isinstance(score.created_at, datetime) else score.created_at,
            }
            for score in scores
        ],
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def build_artifacts(session: Session, username: str) -> list[ExportedFile]:
    """Render one reader's study material into workspace files.

    Pure database reads and string building: no network, no filesystem. The
    workspace client is what makes it an export, so this can be tested by
    asserting on the files alone.
    """
    name = str(username or "").strip()
    if not name:
        raise WorkspaceExportError("A username is required to export study material")

    sessions = list(
        session.exec(
            select(StudySession)
            .where(StudySession.username == name)
            .order_by(StudySession.updated_at.desc())
        ).all()
    )

    files: list[ExportedFile] = []
    for row in sessions:
        turns = list(
            session.exec(
                select(StudySessionTurn)
                .where(StudySessionTurn.session_id == row.id)
                .order_by(StudySessionTurn.created_at)
            ).all()
        )
        files.append(ExportedFile(_session_filename(row), _journal_markdown(row, turns)))

    verses = list(
        session.exec(
            select(MemoryVerse)
            .where(MemoryVerse.username == name)
            .order_by(MemoryVerse.set_id, MemoryVerse.due_on)
        ).all()
    )
    by_set: dict[str, list[MemoryVerse]] = {}
    for verse in verses:
        by_set.setdefault(str(verse.set_id or "").strip(), []).append(verse)
    for set_id, members in sorted(by_set.items()):
        files.append(ExportedFile(_memory_filename(set_id), _memory_set_payload(set_id, members)))

    scores = list(
        session.exec(
            select(GameScore)
            .where(GameScore.username == name)
            .order_by(GameScore.created_at)
        ).all()
    )
    if scores:
        files.append(ExportedFile("quiz/results.json", _quiz_payload(scores)))

    # The manifest is written last so it can name everything above it, which is
    # what lets a family see the shape of the export without opening each file.
    manifest = {
        "username": name,
        "exported_from": "jarvis-bible",
        "session_count": len(sessions),
        "memory_set_count": len(by_set),
        "quiz_result_count": len(scores),
        "files": [item.relative_path for item in files],
    }
    files.append(
        ExportedFile("study/index.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    )
    return files


class WorkspaceClient:
    """Write files into a workspace through the workspace runtime service.

    The runtime owns path safety, quotas and the internal secret check, so the
    Bible service never touches the workspace directory itself. Every call is
    one file write; there is no batching endpoint to depend on.
    """

    def __init__(
        self,
        *,
        workspace_url: str,
        internal_secret: str,
        session_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.workspace_url = str(workspace_url or "").strip().rstrip("/")
        self.internal_secret = str(internal_secret or "")
        self._session_factory = session_factory

    def _endpoint(self, path: str) -> str:
        if not self.workspace_url:
            raise WorkspaceUnavailable(
                "The workspace runtime URL is not resolved, so study material cannot "
                "be exported. Set WORKSPACE_RUNTIME_SVC_URL."
            )
        if not self.internal_secret:
            raise WorkspaceUnavailable(
                "The internal secret is not set, so the workspace runtime will refuse "
                "the export. Set INTERNAL_SECRET."
            )
        return f"{self.workspace_url}{path}"

    async def write_file(self, workspace_id: str, relative_path: str, content: str) -> None:
        url = self._endpoint("/files/write")
        payload = {
            "workspace_id": workspace_id,
            "relative_path": relative_path,
            "content": content,
            "create_parents": True,
        }
        headers = {"X-Internal-Secret": self.internal_secret}
        factory = self._session_factory
        if factory is not None:
            await self._write_with(factory(), url, payload, headers)
            return
        timeout = aiohttp.ClientTimeout(total=WRITE_TIMEOUT_SECONDS)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as client:
                await self._write_with(client, url, payload, headers)
        except aiohttp.ClientError as exc:
            raise WorkspaceUnavailable(
                f"Could not reach the workspace runtime at {url}: {exc}"
            ) from exc

    async def _write_with(self, client: Any, url: str, payload: dict, headers: dict) -> None:
        async with client.post(url, json=payload, headers=headers) as response:
            if response.status >= 400:
                detail = (await response.text())[:300]
                raise WorkspaceExportError(
                    f"Workspace rejected {payload['relative_path']} (status {response.status}): {detail}"
                )


async def export_study_material(
    session: Session,
    *,
    username: str,
    workspace_id: str,
    client: WorkspaceClient,
) -> ExportResult:
    """Write one reader's study material into ``workspace_id``."""
    destination = str(workspace_id or "").strip()
    if not destination:
        raise WorkspaceUnavailable(
            f"No workspace is configured for study export. Set {WORKSPACE_EXPORT_SETTING} "
            "in Settings to the workspace that should hold the study material."
        )
    artifacts = build_artifacts(session, username)
    if len(artifacts) > MAX_FILES:
        raise WorkspaceExportError(
            f"This export would write {len(artifacts)} files, over the {MAX_FILES} file limit. "
            "Archive older study sessions before exporting."
        )
    result = ExportResult(workspace_id=destination)
    for artifact in artifacts:
        await client.write_file(destination, artifact.relative_path, artifact.content)
        result.files.append(artifact)
    return result


SettingsProvider = Callable[[], Awaitable[dict[str, str]]]


async def configured_workspace(settings_provider: SettingsProvider) -> str:
    """The workspace this household opted into, or ``""`` if they have not."""
    live = await settings_provider() or {}
    return str(live.get(WORKSPACE_EXPORT_SETTING) or "").strip()
