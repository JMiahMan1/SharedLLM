"""Tests for parent-approved stories and homework helper."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from services.bible import main as bible_main
from services.bible.models import (
    BibleBook,
    BibleEdition,
    BibleVerse,
    BibleVersion,
    ChildStorySession,
    ImportedBook,
    ImportedBookChapter,
    ParentApprovedStorySource,
    UserBibleState,
    utcnow,
)


def _create_test_corpus(session: Session) -> None:
    """Create test Bible corpus."""
    session.add(
        BibleVersion(
            code="kjv",
            name="King James Version",
            language="en",
            license_class="public_domain",
            verse_count=31102,
        )
    )
    session.add(
        BibleEdition(
            code="kjv",
            version_code="kjv",
            name="KJV Text Only",
            publisher="",
            language="en",
            license_class="public_domain",
        )
    )
    session.add(
        BibleBook(
            version_code="kjv",
            osis="Gen",
            name="Genesis",
            order=1,
            chapters=50,
        )
    )
    for i, text in enumerate(
        [
            "In the beginning God created the heaven and the earth.",
            "And the earth was without form, and void; and darkness was upon the face of the deep.",
            "And God said, Let there be light: and there was light.",
        ],
        1,
    ):
        session.add(
            BibleVerse(
                version_code="kjv",
                osis="Gen",
                chapter=1,
                verse=i,
                text=text,
            )
        )
    session.commit()


def _default_roster() -> dict[str, dict]:
    return {
        "parent": {
            "username": "parent",
            "display_name": "Parent",
            "family_role": "mother",
            "is_admin": False,
        },
        "dad": {
            "username": "dad",
            "display_name": "Dad",
            "family_role": "father",
            "is_admin": True,
        },
        "child": {
            "username": "child",
            "display_name": "Child",
            "family_role": "child",
            "mother_username": "parent",
            "is_admin": False,
        },
        "otherchild": {
            "username": "otherchild",
            "display_name": "Other Child",
            "family_role": "child",
            "mother_username": "parent",
            "is_admin": False,
        },
        "teen": {
            "username": "teen",
            "display_name": "Teen",
            "family_role": "teen",
            "mother_username": "parent",
            "is_admin": False,
        },
        "otherparent": {
            "username": "otherparent",
            "display_name": "Other Parent",
            "family_role": "mother",
            "is_admin": False,
        },
        "otherparentchild": {
            "username": "otherparentchild",
            "display_name": "Other Parent Child",
            "family_role": "child",
            "mother_username": "otherparent",
            "is_admin": False,
        },
        "other": {
            "username": "other",
            "display_name": "Other Adult",
            "family_role": "adult_child",
            "is_admin": False,
        },
    }


def _cleanup_all(session: Session) -> None:
    """Clean up all test data."""
    for model in [
        ParentApprovedStorySource,
        ChildStorySession,
        UserBibleState,
        ImportedBookChapter,
        ImportedBook,
        BibleVerse,
        BibleBook,
        BibleEdition,
        BibleVersion,
    ]:
        for row in session.exec(select(model)).all():
            session.delete(row)
    session.commit()


@pytest.fixture(autouse=True)
def _mock_identity_roster(monkeypatch):
    roster = _default_roster()

    async def _fake_roster():
        return roster

    monkeypatch.setattr(bible_main, "_fetch_identity_roster", _fake_roster)
    return roster


class TestParentApprovedStories:
    """Tests for parent-approved story sources."""

    @pytest.fixture(autouse=True)
    def setup_db(self, reader_db: Session):
        _create_test_corpus(reader_db)
        yield
        _cleanup_all(reader_db)

    def test_create_bible_story_source(self, loaded_client: TestClient):
        """Parent can create a Bible story source for their child."""
        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "child",
                "title": "Creation Story",
                "source_type": "bible",
                "bible_reference": "Genesis 1:1-3",
                "bible_version": "kjv",
                "bible_edition": "kjv",
                "reading_depth": "child",
                "display_order": 1,
            },
            params={"username": "parent"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["title"] == "Creation Story"
        assert data["source_type"] == "bible"
        assert data["bible_reference"] == "Genesis 1:1-3"
        assert data["bible_version"] == "kjv"
        assert data["reading_depth"] == "child"
        assert data["is_active"] is True
        assert data["child_username"] == "child"
        assert data["parent_username"] == "parent"

    def test_father_can_create_story_source_for_minor(self, loaded_client: TestClient):
        """Father/admin can also create a story source for any minor in the household."""
        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "child",
                "title": "Creation Story",
                "source_type": "bible",
                "bible_reference": "Genesis 1:1-3",
                "bible_version": "kjv",
            },
            params={"username": "dad"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["parent_username"] == "dad"

    def test_create_imported_book_story_source(self, loaded_client: TestClient, reader_db: Session):
        """Parent can create an imported book story source for their child."""
        book = ImportedBook(
            title="The Jesus Storybook Bible",
            author="Sally Lloyd-Jones",
            kind="devotional",
            source="upload",
            chapter_count=1,
        )
        reader_db.add(book)
        reader_db.commit()
        reader_db.refresh(book)

        chapter = ImportedBookChapter(
            book_id=book.id,
            ordinal=1,
            label="Chapter 1: The Story and the Song",
            text="Once upon a time, there was a story...",
            section_id="s-chapter-1",
        )
        reader_db.add(chapter)
        reader_db.commit()

        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "child",
                "title": "The Story and the Song",
                "source_type": "imported_book",
                "book_id": book.id,
                "book_ordinal": 1,
                "reading_depth": "child",
                "display_order": 2,
            },
            params={"username": "parent"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["title"] == "The Story and the Song"
        assert data["source_type"] == "imported_book"
        assert data["book_id"] == book.id
        assert data["book_ordinal"] == 1
        assert data["reading_depth"] == "child"

    def test_parent_cannot_create_for_other_mothers_child(self, loaded_client: TestClient):
        """A mother cannot create a story source for a child linked to a different mother."""
        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "otherparentchild",
                "title": "Creation Story",
                "source_type": "bible",
                "bible_reference": "Genesis 1:1-3",
                "bible_version": "kjv",
            },
            params={"username": "parent"},
        )
        assert response.status_code == 403, response.text

    def test_child_cannot_create_story_source(self, loaded_client: TestClient):
        """A child cannot create their own story source."""
        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "child",
                "title": "Creation Story",
                "source_type": "bible",
                "bible_reference": "Genesis 1:1-3",
                "bible_version": "kjv",
            },
            params={"username": "child"},
        )
        assert response.status_code == 403, response.text

    def test_list_story_sources_parent_sees_all(self, loaded_client: TestClient, reader_db: Session):
        """Parent sees all story sources (active and inactive) when active_only=false."""
        reader_db.add_all(
            [
                ParentApprovedStorySource(
                    parent_username="parent",
                    child_username="child",
                    title="Active Story",
                    source_type="bible",
                    bible_reference="Genesis 1:1",
                    bible_version="kjv",
                    is_active=True,
                    display_order=1,
                ),
                ParentApprovedStorySource(
                    parent_username="parent",
                    child_username="child",
                    title="Inactive Story",
                    source_type="bible",
                    bible_reference="Genesis 2:1",
                    bible_version="kjv",
                    is_active=False,
                    display_order=2,
                ),
            ]
        )
        reader_db.commit()

        response = loaded_client.get(
            "/story-sources",
            params={"username": "parent", "child_username": "child", "active_only": "false"},
        )
        assert response.status_code == 200, response.text
        titles = [s["title"] for s in response.json()]
        assert titles == ["Active Story", "Inactive Story"]

    def test_list_story_sources_child_cannot_bypass_active_filter(
        self, loaded_client: TestClient, reader_db: Session
    ):
        """Child sees only active story sources even when passing active_only=false."""
        reader_db.add_all(
            [
                ParentApprovedStorySource(
                    parent_username="parent",
                    child_username="child",
                    title="Active Story",
                    source_type="bible",
                    bible_reference="Genesis 1:1",
                    bible_version="kjv",
                    is_active=True,
                    display_order=1,
                ),
                ParentApprovedStorySource(
                    parent_username="parent",
                    child_username="child",
                    title="Inactive Story",
                    source_type="bible",
                    bible_reference="Genesis 2:1",
                    bible_version="kjv",
                    is_active=False,
                    display_order=2,
                ),
            ]
        )
        reader_db.commit()

        for active_param in ("true", "false"):
            response = loaded_client.get(
                "/story-sources",
                params={"username": "child", "child_username": "child", "active_only": active_param},
            )
            assert response.status_code == 200, response.text
            data = response.json()
            assert len(data) == 1
            assert data[0]["title"] == "Active Story"

    def test_get_story_content_bible(self, loaded_client: TestClient, reader_db: Session):
        """Child can get the content of a Bible story."""
        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="child",
            title="Creation Story",
            source_type="bible",
            bible_reference="Genesis 1:1-3",
            bible_version="kjv",
            bible_edition="kjv",
            reading_depth="child",
            is_active=True,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)

        response = loaded_client.get(
            f"/stories/{source.id}/content",
            params={"username": "child"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["source_id"] == source.id
        assert data["title"] == "Creation Story"
        assert data["source_type"] == "bible"
        assert "Verse 1:1 in Gen" in data["text"]
        assert data["reading_depth"] == "child"
        assert data["chunks"] is not None
        assert len(data["chunks"]) > 0

    def test_get_story_content_imported_book_long_chapter_graceful_chunks(
        self, loaded_client: TestClient, reader_db: Session
    ):
        """Very long imported chapters still return readable text even if over TTS limit."""
        book = ImportedBook(
            title="Long Book",
            author="Author",
            kind="study",
            source="upload",
            chapter_count=1,
        )
        reader_db.add(book)
        reader_db.commit()
        reader_db.refresh(book)

        chapter = ImportedBookChapter(
            book_id=book.id,
            ordinal=1,
            label="Chapter 1",
            text="A very long chapter. " * 1000,
            section_id="s-ch1",
        )
        reader_db.add(chapter)
        reader_db.commit()

        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="child",
            title="Long Story",
            source_type="imported_book",
            book_id=book.id,
            book_ordinal=1,
            reading_depth="child",
            is_active=True,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)

        response = loaded_client.get(
            f"/stories/{source.id}/content",
            params={"username": "child"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["text"].startswith("A very long chapter.")
        assert data["chunks"] is None

    def test_update_and_delete_story_source(self, loaded_client: TestClient, reader_db: Session):
        """Parent can update and delete a story source."""
        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="child",
            title="Original Title",
            source_type="bible",
            bible_reference="Genesis 1:1",
            bible_version="kjv",
            is_active=True,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)

        response = loaded_client.put(
            f"/story-sources/{source.id}",
            json={"title": "Updated Title", "is_active": False},
            params={"username": "parent"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["title"] == "Updated Title"
        assert response.json()["is_active"] is False

        source_id = source.id
        del_resp = loaded_client.delete(
            f"/story-sources/{source_id}",
            params={"username": "parent"},
        )
        assert del_resp.status_code == 200, del_resp.text
        assert del_resp.json()["deleted"] is True
        reader_db.expire_all()
        assert (
            reader_db.exec(
                select(ParentApprovedStorySource).where(ParentApprovedStorySource.id == source_id)
            ).first()
            is None
        )
        assert (
            loaded_client.get(f"/story-sources/{source_id}", params={"username": "parent"}).status_code
            == 404
        )

    def test_purge_and_orphan_scan_handle_story_tables(self, reader_db: Session):
        """purge_bible_user and _bible_orphans handle child_username/parent_username columns cleanly."""
        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="child",
            title="Creation",
            source_type="bible",
            bible_reference="Genesis 1:1",
            bible_version="kjv",
            is_active=True,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)
        reader_db.add(
            ChildStorySession(
                child_username="child",
                story_source_id=source.id,
                kind="read",
                completed=True,
            )
        )
        reader_db.commit()

        orphans = bible_main._bible_orphans(reader_db, {"parent"})
        assert "child" in orphans.get("parentapprovedstorysource.child_username", [])
        assert "child" in orphans.get("childstorysession.child_username", [])

        removed = bible_main.purge_bible_user(reader_db, "child")
        assert removed.get("childstorysession") == 1
        assert removed.get("parentapprovedstorysource") == 1


class TestHomeworkHelper:
    """Tests for the homework helper feature."""

    @pytest.fixture(autouse=True)
    def setup_db(self, reader_db: Session):
        _create_test_corpus(reader_db)
        yield
        _cleanup_all(reader_db)

    def test_homework_ask_uses_parent_selected_depth_and_records_session(
        self, loaded_client: TestClient, reader_db: Session, monkeypatch
    ):
        """Homework helper uses parent-selected depth and records session for parent visibility."""
        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="child",
            title="Creation Story",
            source_type="bible",
            bible_reference="Genesis 1:1-3",
            bible_version="kjv",
            bible_edition="kjv",
            reading_depth="child",
            is_active=True,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)

        async def mock_ask(**kwargs):
            assert kwargs["depth"] == "child"
            return "God created the world in the beginning."

        monkeypatch.setattr("services.bible.study_ask.ask", mock_ask)
        monkeypatch.setattr("services.bible.main.GATEWAY_INTERNAL_URL", "http://test")

        response = loaded_client.post(
            "/homework/ask",
            json={"source_id": source.id, "question": "Who created the world?"},
            params={"username": "child"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["depth_used"] == "child"
        assert data["answer"] == "God created the world in the beginning."

        sessions = reader_db.exec(
            select(ChildStorySession).where(ChildStorySession.child_username == "child")
        ).all()
        assert len(sessions) == 1
        assert sessions[0].kind == "homework"
        assert sessions[0].question == "Who created the world?"

    def test_homework_ask_defaults_to_role_depth(
        self, loaded_client: TestClient, reader_db: Session, monkeypatch
    ):
        """Homework helper falls back to child/teen role depth when source has no override."""
        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="teen",
            title="Creation Story",
            source_type="bible",
            bible_reference="Genesis 1:1-3",
            bible_version="kjv",
            bible_edition="kjv",
            reading_depth=None,
            is_active=True,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)

        async def mock_ask(**kwargs):
            assert kwargs["depth"] == "teen"
            return "God created the heavens and the earth."

        monkeypatch.setattr("services.bible.study_ask.ask", mock_ask)
        monkeypatch.setattr("services.bible.main.GATEWAY_INTERNAL_URL", "http://test")

        response = loaded_client.post(
            "/homework/ask",
            json={"source_id": source.id, "question": "Who created the world?"},
            params={"username": "teen"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["depth_used"] == "teen"


class TestStorySessionsVisibility:
    """Tests for parent visibility into child's story sessions."""

    @pytest.fixture(autouse=True)
    def setup_db(self, reader_db: Session):
        yield
        _cleanup_all(reader_db)

    def test_parent_can_see_child_story_sessions_and_non_parent_cannot(
        self, loaded_client: TestClient, reader_db: Session
    ):
        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="child",
            title="Creation Story",
            source_type="bible",
            bible_reference="Genesis 1:1",
            bible_version="kjv",
            is_active=True,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)

        reader_db.add(
            ChildStorySession(
                child_username="child",
                story_source_id=source.id,
                kind="homework",
                question="Who created the world?",
                answer="God created the world.",
                depth_used="child",
                completed=True,
                completed_at=utcnow(),
            )
        )
        reader_db.commit()

        ok = loaded_client.get(
            "/story-sessions",
            params={"username": "parent", "child_username": "child"},
        )
        assert ok.status_code == 200, ok.text
        assert len(ok.json()) == 1
        assert ok.json()[0]["question"] == "Who created the world?"

        denied = loaded_client.get(
            "/story-sessions",
            params={"username": "other", "child_username": "child"},
        )
        assert denied.status_code == 403, denied.text


class TestInvalidStorySource:
    """Tests for invalid story source scenarios."""

    @pytest.fixture(autouse=True)
    def setup_db(self, reader_db: Session):
        _create_test_corpus(reader_db)
        yield
        _cleanup_all(reader_db)

    def test_invalid_bible_reference_rejected(self, loaded_client: TestClient):
        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "child",
                "title": "Invalid Story",
                "source_type": "bible",
                "bible_reference": "Genesis 999:999",
                "bible_version": "kjv",
            },
            params={"username": "parent"},
        )
        assert response.status_code == 422, response.text

    def test_invalid_bible_version_rejected(self, loaded_client: TestClient):
        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "child",
                "title": "Invalid Story",
                "source_type": "bible",
                "bible_reference": "Genesis 1:1",
                "bible_version": "nonexistent",
            },
            params={"username": "parent"},
        )
        assert response.status_code == 422, response.text

    def test_invalid_imported_book_rejected(self, loaded_client: TestClient):
        response = loaded_client.post(
            "/story-sources",
            json={
                "child_username": "child",
                "title": "Invalid Story",
                "source_type": "imported_book",
                "book_id": 99999,
                "book_ordinal": 1,
            },
            params={"username": "parent"},
        )
        assert response.status_code == 404, response.text

    def test_child_cannot_access_inactive_story_but_parent_can(
        self, loaded_client: TestClient, reader_db: Session
    ):
        source = ParentApprovedStorySource(
            parent_username="parent",
            child_username="child",
            title="Inactive Story",
            source_type="bible",
            bible_reference="Genesis 1:1",
            bible_version="kjv",
            is_active=False,
        )
        reader_db.add(source)
        reader_db.commit()
        reader_db.refresh(source)

        assert (
            loaded_client.get(f"/stories/{source.id}/content", params={"username": "child"}).status_code
            == 404
        )
        assert (
            loaded_client.get(f"/story-sources/{source.id}", params={"username": "child"}).status_code
            == 404
        )
        assert (
            loaded_client.get(f"/stories/{source.id}/content", params={"username": "parent"}).status_code
            == 200
        )
