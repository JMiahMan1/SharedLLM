"""Tests for exporting a reader's study material into a family workspace.

The export is deliberately split: ``build_artifacts`` is pure (database in,
strings out) and the workspace client is the only thing that talks over
HTTP. That is what lets these tests prove the journal, memory sets, quiz
results and manifest are right without a running workspace runtime.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from services.bible import book_routes, workspace_export
from services.bible.models import GameScore, MemoryVerse, StudySession, StudySessionTurn
from services.bible.tests.conftest import auth


def _session_with_turn(session: Session, username: str = "reader") -> StudySession:
    row = StudySession(
        username=username,
        title="John 3:16",
        reference="John 3:16",
        version="kjv",
        edition="",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    session.add(
        StudySessionTurn(
            session_id=int(row.id),
            question="Why did Jesus speak about being born again?",
            answer="Nicodemus needed a spiritual birth, not a second physical one.",
            references=json.dumps(["John 3:3"]),
        )
    )
    session.commit()
    return row


class _FakeClient:
    """Records every write instead of calling the workspace runtime."""

    def __init__(self) -> None:
        self.writes: list[tuple[str, str, str]] = []

    async def write_file(self, workspace_id: str, relative_path: str, content: str) -> None:
        self.writes.append((workspace_id, relative_path, content))


class _FailingClient(_FakeClient):
    async def write_file(self, workspace_id: str, relative_path: str, content: str) -> None:
        raise workspace_export.WorkspaceUnavailable("workspace runtime is down")


def test_the_journal_holds_the_questions_and_citations(loaded: Session):
    _session_with_turn(loaded)
    files = {item.relative_path: item.content for item in workspace_export.build_artifacts(loaded, "reader")}

    journal = [path for path in files if path.startswith("study/journal/")]
    assert len(journal) == 1
    body = files[journal[0]]
    assert body.startswith("# John 3:16")
    assert "John 3:16" in body
    assert "born again" in body
    assert "Nicodemus needed a spiritual birth" in body
    # The citation travels with the turn, so the journal is citable offline.
    assert "References: John 3:3" in body


def test_memory_sets_are_one_json_file_per_set(loaded: Session):
    loaded.add(MemoryVerse(username="reader", ref="Psalm 23:1", osis="Ps.23.1", set_id="psalms", level=2))
    loaded.add(MemoryVerse(username="reader", ref="Psalm 23:2", osis="Ps.23.2", set_id="psalms", level=1))
    loaded.add(MemoryVerse(username="reader", ref="Romans 8:28", osis="Rom.8.28", set_id=""))
    loaded.commit()

    files = {item.relative_path: item.content for item in workspace_export.build_artifacts(loaded, "reader")}
    psalms = json.loads(files["memory/sets/psalms.json"])
    assert psalms["set_id"] == "psalms"
    assert psalms["count"] == 2
    assert [verse["ref"] for verse in psalms["verses"]] == ["Psalm 23:1", "Psalm 23:2"]
    assert psalms["verses"][0]["level"] == 2

    # A verse with no set is still exported, under a name that says so.
    unsorted = json.loads(files["memory/sets/unsorted.json"])
    assert unsorted["count"] == 1
    assert unsorted["verses"][0]["ref"] == "Romans 8:28"


def test_quiz_results_are_exported_when_there_are_any(loaded: Session):
    loaded.add(GameScore(username="reader", mode="guess_reference", day="2026-12-20", correct=4, total=5))
    loaded.commit()

    files = {item.relative_path: item.content for item in workspace_export.build_artifacts(loaded, "reader")}
    results = json.loads(files["quiz/results.json"])
    assert results["count"] == 1
    assert results["results"][0]["mode"] == "guess_reference"
    assert results["results"][0]["correct"] == 4


def test_the_manifest_names_every_exported_file(loaded: Session):
    _session_with_turn(loaded)
    files = {item.relative_path: item.content for item in workspace_export.build_artifacts(loaded, "reader")}
    manifest = json.loads(files["study/index.json"])
    assert manifest["username"] == "reader"
    assert manifest["session_count"] == 1
    listed = set(manifest["files"])
    assert listed <= set(files)
    assert any(path.startswith("study/journal/") for path in listed)


def test_another_readers_material_is_never_exported(loaded: Session):
    _session_with_turn(loaded, "reader")
    _session_with_turn(loaded, "someone-else")
    files = [item.relative_path for item in workspace_export.build_artifacts(loaded, "reader")]
    assert len([path for path in files if path.startswith("study/journal/")]) == 1


def test_export_writes_every_artifact_into_the_workspace(loaded: Session):
    _session_with_turn(loaded)
    client = _FakeClient()

    import asyncio

    outcome = asyncio.run(
        workspace_export.export_study_material(
            loaded, username="reader", workspace_id="family-study", client=client
        )
    )
    assert outcome.workspace_id == "family-study"
    assert outcome.files
    written = {path for workspace, path, _ in client.writes if workspace == "family-study"}
    assert {item.relative_path for item in outcome.files} == written
    assert "study/index.json" in written


def test_export_without_a_workspace_names_the_setting():
    async def no_settings() -> dict[str, str]:
        return {}

    import asyncio

    assert asyncio.run(workspace_export.configured_workspace(no_settings)) == ""


def test_export_requires_a_workspace_id(loaded: Session):
    import asyncio

    with pytest.raises(workspace_export.WorkspaceUnavailable) as excinfo:
        asyncio.run(
            workspace_export.export_study_material(
                loaded, username="reader", workspace_id="", client=_FakeClient()
            )
        )
    assert workspace_export.WORKSPACE_EXPORT_SETTING in str(excinfo.value)


def test_a_failed_write_is_reported_not_swallowed(loaded: Session):
    import asyncio

    _session_with_turn(loaded)
    with pytest.raises(workspace_export.WorkspaceUnavailable):
        asyncio.run(
            workspace_export.export_study_material(
                loaded, username="reader", workspace_id="family-study", client=_FailingClient()
            )
        )


def test_the_route_says_so_when_no_workspace_is_configured(loaded_client: TestClient, monkeypatch):
    async def no_settings() -> dict[str, str]:
        return {}

    monkeypatch.setattr(book_routes, "_live_settings", no_settings)
    response = loaded_client.post("/study/sessions/export", params={"username": "reader"}, headers=auth())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is False
    assert body["setting"] == workspace_export.WORKSPACE_EXPORT_SETTING
    assert "Set" in body["reason"]


def test_the_route_exports_into_the_configured_workspace(loaded_client: TestClient, monkeypatch):
    async def workspace_settings() -> dict[str, str]:
        return {workspace_export.WORKSPACE_EXPORT_SETTING: "family-study"}

    client = _FakeClient()
    monkeypatch.setattr(book_routes, "_live_settings", workspace_settings)
    monkeypatch.setattr(book_routes, "_workspace_export_client", lambda: client)

    created = loaded_client.post(
        "/study/sessions",
        json={"username": "reader", "reference": "John 3:16", "version": "kjv", "title": "John 3:16"},
        headers=auth(),
    )
    assert created.status_code == 200, created.text
    session_id = created.json()["session"]["id"]
    added = loaded_client.post(
        f"/study/sessions/{session_id}/turn",
        params={"username": "reader"},
        json={"question": "Who was Nicodemus?", "answer": "A Pharisee.", "references": ["John 3:1"]},
        headers=auth(),
    )
    assert added.status_code == 200, added.text

    response = loaded_client.post("/study/sessions/export", params={"username": "reader"}, headers=auth())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True
    assert body["workspace_id"] == "family-study"
    assert body["count"] >= 2
    paths = {item["relative_path"] for item in body["files"]}
    assert any(path.startswith("study/journal/") for path in paths)
    assert "study/index.json" in paths
    assert {path for _, path, _ in client.writes} == paths
