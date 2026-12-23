"""Jarvis-authored Bible quiz questions: corpus verification, banking, and playback."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from services.bible import books as bible_books
from services.bible import games, quiz_authoring
from services.bible import main as bible_main
from services.bible.models import AuthoredQuestion, BibleBook, BibleVerse, BibleVersion


@pytest.fixture()
def authoring_client(tmp_path, monkeypatch):
    db = tmp_path / "bible_author.db"
    monkeypatch.setenv("BIBLE_DATABASE_URL", f"sqlite:///{db}")
    engine = bible_main.create_engine(f"sqlite:///{db}", connect_args={"check_same_thread": False})
    bible_main.SQLModel.metadata.create_all(engine)

    def _override_session():
        with Session(engine) as session:
            yield session

    bible_main.app.dependency_overrides[bible_main.get_session] = _override_session
    with Session(engine) as session:
        session.add(BibleVersion(code="kjv", name="King James Version", language="en", is_default=True))
        verses = [
            ("John", 3, 16, "For God so loved the world, that he gave his only begotten Son, that whosoever believeth in him should not perish."),
            ("Ps", 23, 1, "The LORD is my shepherd; I shall not want for anything in green pastures."),
            ("Rom", 8, 28, "And we know that all things work together for good to them that love God."),
            ("Prov", 3, 5, "Trust in the LORD with all thine heart; and lean not unto thine own understanding."),
            ("Gen", 1, 1, "In the beginning God created the heaven and the earth with great majesty."),
            ("Matt", 5, 14, "Ye are the light of the world. A city that is set on an hill cannot be hid."),
            ("Phil", 4, 13, "I can do all things through Christ which strengtheneth me in every season."),
            ("Isa", 40, 31, "But they that wait upon the LORD shall renew their strength and mount up with wings."),
            ("Josh", 1, 9, "Be strong and of a good courage; be not afraid, neither be thou dismayed."),
            ("Rom", 12, 2, "And be not conformed to this world: but be ye transformed by the renewing of your mind."),
        ]
        for osis, ch, v, txt in verses:
            session.add(BibleVerse(version_code="kjv", osis=osis, chapter=ch, verse=v, text=txt))
        for osis in dict.fromkeys(v[0] for v in verses):
            meta = bible_books.BOOK_BY_OSIS[osis]
            session.add(
                BibleBook(
                    version_code="kjv",
                    osis=osis,
                    name=meta["name"],
                    order=meta["order"],
                    chapters=meta["chapters"],
                )
            )
        session.commit()

    with TestClient(bible_main.app) as client:
        yield engine, client
    bible_main.app.dependency_overrides.pop(bible_main.get_session, None)


def test_parse_drafts_handles_fenced_json_and_rejects_empty():
    fenced = '```json\n{"questions":[{"kind":"which_book","reference":"John 3:16","prompt":"Book?","answer":"John","distractors":["Mark","Luke","Acts"]}]}\n```'
    drafts = quiz_authoring.parse_drafts(fenced)
    assert len(drafts) == 1
    assert drafts[0].reference == "John 3:16"

    with pytest.raises(quiz_authoring.AuthoringError):
        quiz_authoring.parse_drafts("no json here")
    with pytest.raises(quiz_authoring.AuthoringError):
        quiz_authoring.parse_drafts('{"questions": []}')


def test_verify_draft_checks_corpus_for_all_three_kinds(authoring_client):
    engine, _ = authoring_client
    with Session(engine) as session:
        ok_book = quiz_authoring.verify_draft(
            session,
            "kjv",
            quiz_authoring.Draft(
                kind="which_book",
                reference="John 3:16",
                prompt="Which book is this verse from?",
                answer="John",
                distractors=["Psalms", "Romans", "Genesis"],
            ),
        )
        assert ok_book is not None
        assert ok_book.answer == "John"
        assert len(set(ok_book.options)) == 4

        # Wrong book answer is rejected.
        assert quiz_authoring.verify_draft(
            session,
            "kjv",
            quiz_authoring.Draft(
                kind="which_book",
                reference="John 3:16",
                prompt="Which book?",
                answer="Matthew",
                distractors=["Psalms", "Romans", "Genesis"],
            ),
        ) is None

        # Valid fill_blank accepted; distractor present in verse rejected.
        ok_blank = quiz_authoring.verify_draft(
            session,
            "kjv",
            quiz_authoring.Draft(
                kind="fill_blank",
                reference="Ps 23:1",
                prompt="Which word fills the gap?",
                answer="shepherd",
                distractors=["harvest", "mountain", "river"],
            ),
        )
        assert ok_blank is not None
        assert ok_blank.answer == "shepherd"

        bad_blank = quiz_authoring.verify_draft(
            session,
            "kjv",
            quiz_authoring.Draft(
                kind="fill_blank",
                reference="Ps 23:1",
                prompt="Which word fills the gap?",
                answer="shepherd",
                distractors=["pastures", "green", "LORD"],  # all appear in the verse!
            ),
        )
        assert bad_blank is None

        # Valid guess_the_verse requires three real distinct references in the corpus.
        ok_ref = quiz_authoring.verify_draft(
            session,
            "kjv",
            quiz_authoring.Draft(
                kind="guess_the_verse",
                reference="Rom 8:28",
                prompt="Which verse is this?",
                answer="Romans 8:28",
                distractors=["John 3:16", "Ps 23:1", "Gen 1:1"],
            ),
        )
        assert ok_ref is not None
        assert len(set(ok_ref.options)) == 4

        # Hallucinated verse reference is rejected.
        assert quiz_authoring.verify_draft(
            session,
            "kjv",
            quiz_authoring.Draft(
                kind="guess_the_verse",
                reference="John 99:99",
                prompt="Which verse?",
                answer="John 99:99",
                distractors=["John 3:16", "Ps 23:1", "Gen 1:1"],
            ),
        ) is None


def test_authored_game_skips_corrupted_row_when_enough_valid_rows_exist(authoring_client):
    engine, _ = authoring_client
    with Session(engine) as session:
        # Insert 9 valid authored questions + 1 corrupted (missing options).
        valid_coords = [
            ("John", 3, 16, "John 3:16", "John"),
            ("Ps", 23, 1, "Psalms 23:1", "Psalms"),
            ("Rom", 8, 28, "Romans 8:28", "Romans"),
            ("Prov", 3, 5, "Proverbs 3:5", "Proverbs"),
            ("Gen", 1, 1, "Genesis 1:1", "Genesis"),
            ("Matt", 5, 14, "Matthew 5:14", "Matthew"),
            ("Phil", 4, 13, "Philippians 4:13", "Philippians"),
            ("Isa", 40, 31, "Isaiah 40:31", "Isaiah"),
            ("Josh", 1, 9, "Joshua 1:9", "Joshua"),
        ]
        for osis, ch, v, ref, book in valid_coords:
            session.add(
                AuthoredQuestion(
                    version_code="kjv",
                    kind="which_book",
                    osis=osis,
                    chapter=ch,
                    verse=v,
                    reference=ref,
                    prompt="Which book?",
                    answer=book,
                    options=json.dumps([book, "Acts", "Luke", "Mark"]),
                )
            )
        session.add(
            AuthoredQuestion(
                version_code="kjv",
                kind="which_book",
                osis="Rom",
                chapter=12,
                verse=2,
                reference="Romans 12:2",
                prompt="Broken",
                answer="Romans",
                options=json.dumps(["Romans"]),  # fewer than 4 options -> skipped
            )
        )
        session.commit()

        qs = games.build(session, "authored", "seed-1", "kjv")
        assert len(qs) == 8
        assert [q.id for q in qs] == list(range(8))


def test_admin_quiz_author_and_bank_endpoints(authoring_client, monkeypatch):
    _engine, client = authoring_client

    async def fake_collect(**kwargs):
        return [
            quiz_authoring.Draft(
                kind="which_book",
                reference="John 3:16",
                prompt="Which book is this verse from?",
                answer="John",
                distractors=["Psalms", "Romans", "Genesis"],
            ),
            quiz_authoring.Draft(
                kind="fill_blank",
                reference="John 99:1",  # hallucinated -> dropped
                prompt="Missing?",
                answer="nothing",
                distractors=["a", "b", "c"],
            ),
        ]

    monkeypatch.setattr(quiz_authoring, "collect_drafts", fake_collect)
    monkeypatch.setattr(
        quiz_authoring,
        "passages_for_authoring",
        lambda session, code, **kw: [{"reference": "John 3:16", "book_name": "John", "chapter": 3, "verse": 16, "text": "For God so loved the world"}],
    )

    headers = {"X-Internal-Secret": bible_main.INTERNAL_SECRET}
    resp = client.post("/admin/quiz/author", json={"version": "kjv", "count": 2}, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["drafted"] == 2
    assert body["verified"] == 1
    assert body["saved"] == 1
    assert body["dropped"] == 1
    assert body["bank"]["total"] == 1

    # Re-running deduplicates and saves 0 duplicates.
    resp2 = client.post("/admin/quiz/author", json={"version": "kjv", "count": 2}, headers=headers)
    assert resp2.status_code == 200
    assert resp2.json()["saved"] == 0

    bank = client.get("/admin/quiz/bank", params={"version": "kjv"}, headers=headers)
    assert bank.status_code == 200
    assert bank.json()["total"] == 1
