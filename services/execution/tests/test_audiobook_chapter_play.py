"""A requested chapter of a book: "Play chapter 5 of <title>" reaches ABS with a chapter number.

The book is invented and every chapter title is generic. Real books carry front matter
(introductions, interviews) before the author's chapter one, so a chapter is found by
the number its own title carries, never by list position: "Chapter Five: The Key" is
the eighth entry of the fixture below and still the chapter a request for chapter five
must play. No network: the ABS session, Home Assistant state and Music Assistant
command are all fakes.
"""
import pytest
from pydantic import ValidationError

from services.execution import abs_session_state
from services.execution.handlers import audiobookshelf
from services.execution.schemas import AudiobookshelfRequest, UserContext

ENTITY = "media_player.living_room"

# Front matter first: "Chapter Five" is the eighth entry, never the fifth.
CHAPTERS = [
    {"title": "Introduction", "start": 0.0, "end": 120.0},
    {"title": "About the Author", "start": 120.0, "end": 300.0},
    {"title": "Author Interview", "start": 300.0, "end": 900.0},
    {"title": "Chapter One: The Harbour", "start": 900.0, "end": 1500.0},
    {"title": "Chapter Two: The Map", "start": 1500.0, "end": 2100.0},
    {"title": "Chapter Three: The Storm", "start": 2100.0, "end": 2700.0},
    {"title": "Chapter Four: The Light", "start": 2700.0, "end": 3300.0},
    {"title": "Chapter Five: The Key", "start": 3300.0, "end": 4200.0},
    {"title": "Chapter Six: The Door", "start": 4200.0, "end": 5100.0},
]

BOOK = {
    "id": "book-ch",
    "media": {
        "metadata": {"title": "The Meridian Key"},
        "duration": 5100.0,
        "tracks": [{"index": 1, "duration": 5100.0}],
        "chapters": CHAPTERS,
    },
}

# The same book split in two files: chapter five (3300 s) sits in track 2 (from 2400 s).
MULTITRACK_BOOK = {
    "id": "book-ch",
    "media": {
        "metadata": {"title": "The Meridian Key"},
        "duration": 5100.0,
        "tracks": [
            {"index": 1, "duration": 2400.0},
            {"index": 2, "duration": 2700.0},
        ],
        "chapters": CHAPTERS,
    },
}

# Saved progress deep in chapter six: an explicit chapter must override it.
SESSION = {
    "id": "sess-ch",
    "currentTime": 4500.0,
    "audioTracks": [{"index": 1, "startOffset": 0.0, "duration": 5100.0}],
}
# The same session for the two-file book: the segments the session knows about.
SESSION_MULTITRACK = {
    "id": "sess-ch",
    "currentTime": 4500.0,
    "audioTracks": [
        {"index": 1, "startOffset": 0.0, "duration": 2400.0},
        {"index": 2, "startOffset": 2400.0, "duration": 2700.0},
    ],
}

MA_STATE = {
    "state": "playing",
    "attributes": {
        "source": "Music Assistant Queue",
        "active_queue": "queue-1",
        "media_title": "The Meridian Key",
    },
}
PLAIN_STATE = {
    "state": "playing",
    "attributes": {"media_title": "The Meridian Key", "media_position": 4500.0},
}


@pytest.fixture(autouse=True)
def _clean_sessions():
    abs_session_state.clear()
    yield
    abs_session_state.clear()


def _ctx(**kw):
    fields = {
        "user": "tester",
        "ha_url": "http://ha.test",
        "ha_token": "ha-token",
        "audiobookshelf_url": "http://abs.test",
        "audiobookshelf_api_key": "abs-key",
        "mass_url": "http://ma.test",
        "mass_token": "ma-token",
    }
    fields.update(kw)
    return UserContext(**fields)


def _req(**kw):
    fields = {"action": "play", "book_id": "book-ch", "entity_id": ENTITY, "user_context": _ctx()}
    fields.update(kw)
    return AudiobookshelfRequest(**fields)


def _patch_play(monkeypatch, book, state, session, calls, started=None):
    async def get_book(*a, **k):
        return book

    async def start(*a, **k):
        if started is not None:
            started.append(a)
        return session

    async def get_state(*a, **k):
        return state

    async def is_roku(*a, **k):
        return False

    async def call_service(ha_url, ha_token, domain, service, entity=None, data=None):
        calls.append({"domain": domain, "service": service, "entity": entity, "data": data or {}})
        return {"ok": True}

    async def resolve(*a, **k):
        return type("R", (), {"ma_uri": "library://audiobook/7", "abs_item_id": "book-ch",
                              "title": "The Meridian Key"})()

    monkeypatch.setattr(audiobookshelf.abs_client, "get_book", get_book)
    monkeypatch.setattr(audiobookshelf.abs_client, "start_playback_session", start)
    monkeypatch.setattr(audiobookshelf.ha_client, "get_state", get_state)
    monkeypatch.setattr(audiobookshelf.ha_client, "call_service", call_service)
    monkeypatch.setattr("services.execution.handlers.roku.is_roku_device", is_roku)
    monkeypatch.setattr(audiobookshelf.ma_library, "resolve_audiobook_uri", resolve)
    monkeypatch.setattr(audiobookshelf, "PLAYBACK_VERIFY_INTERVAL", 0)


class TestChapterPlayOnAPlainPlayer:
    async def test_chapter_five_starts_at_the_titled_chapter_not_the_list_position(self, monkeypatch):
        calls = []
        _patch_play(monkeypatch, BOOK, PLAIN_STATE, SESSION, calls)

        result = await audiobookshelf.handle_audiobookshelf(_req(chapter=5))

        assert result.status == "SUCCESS", result.message
        # The confirmation names the chapter, not just the book.
        assert "The Meridian Key" in result.message
        assert "Chapter Five: The Key" in result.message
        plays = [c for c in calls if c["service"] == "play_media"]
        seeks = [c for c in calls if c["service"] == "media_seek"]
        assert len(plays) == 1
        # Chapter five starts at 3300 s of book time in track 1 (from 0 s): seek 3300 s in.
        assert seeks[0]["data"] == {"seek_position": 3300.0}
        # The saved progress (4500 s) is gone: the session state remembers the chapter start.
        info = abs_session_state.active(ENTITY)
        assert info["current_time"] == 3300.0
        assert info["track_start"] == 0.0
        assert result.detail["chapter"] == 5

    async def test_a_chapter_request_overrides_the_saved_progress(self, monkeypatch):
        # Saved progress is 4500 s (chapter six); chapter two starts at 1500 s.
        calls = []
        _patch_play(monkeypatch, BOOK, PLAIN_STATE, SESSION, calls)

        result = await audiobookshelf.handle_audiobookshelf(_req(chapter=2))

        assert result.status == "SUCCESS", result.message
        assert "Chapter Two: The Map" in result.message
        seeks = [c for c in calls if c["service"] == "media_seek"]
        assert seeks[0]["data"] == {"seek_position": 1500.0}

    async def test_multitrack_book_seeks_within_the_containing_track(self, monkeypatch):
        calls = []
        _patch_play(monkeypatch, MULTITRACK_BOOK, PLAIN_STATE, SESSION_MULTITRACK, calls)

        result = await audiobookshelf.handle_audiobookshelf(_req(chapter=5))

        assert result.status == "SUCCESS", result.message
        plays = [c for c in calls if c["service"] == "play_media"]
        seeks = [c for c in calls if c["service"] == "media_seek"]
        # 3300 s sits in track 2 (startOffset 2400): that track is played, seek 900 s in.
        assert "abs-session/sess-ch/2" in plays[0]["data"]["media_content_id"]
        assert seeks[0]["data"] == {"seek_position": 900.0}
        info = abs_session_state.active(ENTITY)
        assert info["current_time"] == 3300.0
        assert info["track_start"] == 2400.0

    async def test_a_searched_book_can_ask_for_a_chapter_too(self, monkeypatch):
        calls = []
        _patch_play(monkeypatch, BOOK, PLAIN_STATE, SESSION, calls)

        async def _search(*a, **k):
            return {"results": [{"id": "book-ch", "media": {"metadata": {"title": "The Meridian Key"}}}]}

        monkeypatch.setattr(audiobookshelf.abs_client, "search_library", _search)

        result = await audiobookshelf.handle_audiobookshelf(
            AudiobookshelfRequest(action="play", query="The Meridian Key", entity_id=ENTITY,
                                  user_context=_ctx(), chapter=5))

        assert result.status == "SUCCESS", result.message
        seeks = [c for c in calls if c["service"] == "media_seek"]
        assert seeks[0]["data"] == {"seek_position": 3300.0}

    async def test_without_a_chapter_the_book_resumes_as_before(self, monkeypatch):
        calls = []
        _patch_play(monkeypatch, BOOK, PLAIN_STATE, SESSION, calls)

        result = await audiobookshelf.handle_audiobookshelf(_req())

        assert result.status == "SUCCESS", result.message
        assert result.message == "Now playing: The Meridian Key"
        seeks = [c for c in calls if c["service"] == "media_seek"]
        # Saved progress 4500 s: the ordinary resume, untouched.
        assert seeks[0]["data"] == {"seek_position": 4500.0}


class TestChapterPlayOnMusicAssistant:
    async def test_ma_player_is_seeked_to_the_chapter_start_after_playing(self, monkeypatch):
        calls = []
        _patch_play(monkeypatch, BOOK, MA_STATE, SESSION, calls)

        result = await audiobookshelf.handle_audiobookshelf(_req(chapter=5))

        assert result.status == "SUCCESS", result.message
        ma_calls = [c for c in calls if c["domain"] == "music_assistant"]
        assert len(ma_calls) == 1
        assert ma_calls[0]["data"]["media_id"] == "library://audiobook/7"
        seeks = [c for c in calls if c["service"] == "media_seek"]
        # MA queues the whole book as one item and would resume from its own saved
        # progress (4500 s): the seek moves it to the chapter's start in book time.
        assert seeks == [{"domain": "media_player", "service": "media_seek", "entity": ENTITY,
                          "data": {"seek_position": 3300.0}}]
        # MA resumes through its own provider: no ABS session state is kept for it.
        assert abs_session_state.active(ENTITY) is None

    async def test_ma_playback_without_a_chapter_is_not_seeked(self, monkeypatch):
        calls = []
        _patch_play(monkeypatch, BOOK, MA_STATE, SESSION, calls)

        result = await audiobookshelf.handle_audiobookshelf(_req())

        assert result.status == "SUCCESS", result.message
        assert not [c for c in calls if c["service"] == "media_seek"]


class TestChapterThatIsNotThere:
    async def test_a_chapter_past_the_books_chapters_fails_without_playing(self, monkeypatch):
        calls = []
        started = []
        _patch_play(monkeypatch, BOOK, PLAIN_STATE, SESSION, calls, started=started)

        result = await audiobookshelf.handle_audiobookshelf(_req(chapter=9))

        assert result.status == "FAILURE"
        assert "out of range" in result.message
        assert not [c for c in calls if c["service"] == "play_media"]
        assert started == []  # no session is started for a chapter that is not there

    async def test_a_missing_numbered_chapter_is_not_replaced_by_a_position(self, monkeypatch):
        # Chapters numbered one to three only: asking for five must not fall back to the
        # fifth list entry (front matter shifts positions).
        book = {
            "id": "book-short",
            "media": {
                "metadata": {"title": "Three Chapters"},
                "duration": 300.0,
                "tracks": [{"index": 1, "duration": 300.0}],
                "chapters": [
                    {"title": "Introduction", "start": 0.0, "end": 60.0},
                    {"title": "Chapter One", "start": 60.0, "end": 140.0},
                    {"title": "Chapter Two", "start": 140.0, "end": 220.0},
                    {"title": "Chapter Three", "start": 220.0, "end": 300.0},
                ],
            },
        }
        calls = []
        _patch_play(monkeypatch, book, PLAIN_STATE, {"id": "sess-ch", "currentTime": 0.0}, calls)

        result = await audiobookshelf.handle_audiobookshelf(
            AudiobookshelfRequest(action="play", book_id="book-short", entity_id=ENTITY,
                                  user_context=_ctx(), chapter=5))

        assert result.status == "FAILURE"
        assert "Chapter 5" in result.message and "Three Chapters" in result.message
        assert not [c for c in calls if c["service"] == "play_media"]

    async def test_front_matter_is_never_played_as_the_requested_chapter(self, monkeypatch):
        # No chapter title carries a number, so list position is the only reading -- but
        # the first entry is an introduction, and chapter one must not silently be it.
        book = {
            "id": "book-plain",
            "media": {
                "metadata": {"title": "The Quiet Shore"},
                "duration": 400.0,
                "tracks": [{"index": 1, "duration": 400.0}],
                "chapters": [
                    {"title": "Introduction", "start": 0.0, "end": 80.0},
                    {"title": "The Harbour", "start": 80.0, "end": 200.0},
                    {"title": "The Map", "start": 200.0, "end": 400.0},
                ],
            },
        }
        calls = []
        _patch_play(monkeypatch, book, PLAIN_STATE, {"id": "sess-ch", "currentTime": 0.0}, calls)

        first = await audiobookshelf.handle_audiobookshelf(
            AudiobookshelfRequest(action="play", book_id="book-plain", entity_id=ENTITY,
                                  user_context=_ctx(), chapter=1))
        assert first.status == "FAILURE"
        assert "front matter" in first.message
        assert not [c for c in calls if c["service"] == "play_media"]

        # The second entry is a real chapter: position is the reading, and it plays.
        second = await audiobookshelf.handle_audiobookshelf(
            AudiobookshelfRequest(action="play", book_id="book-plain", entity_id=ENTITY,
                                  user_context=_ctx(), chapter=2))
        assert second.status == "SUCCESS", second.message
        assert "The Harbour" in second.message
        seeks = [c for c in calls if c["service"] == "media_seek"]
        assert seeks[-1]["data"] == {"seek_position": 80.0}

    async def test_roman_numeral_titles_are_found_by_their_own_number(self, monkeypatch):
        # "Chapter V" is the sixth entry; list position five would be "Chapter IV".
        book = {
            "id": "book-roman",
            "media": {
                "metadata": {"title": "The Latin Book"},
                "duration": 500.0,
                "tracks": [{"index": 1, "duration": 500.0}],
                "chapters": [
                    {"title": "Preface", "start": 0.0, "end": 50.0},
                    {"title": "Chapter I", "start": 50.0, "end": 130.0},
                    {"title": "Chapter II", "start": 130.0, "end": 210.0},
                    {"title": "Chapter III", "start": 210.0, "end": 290.0},
                    {"title": "Chapter IV", "start": 290.0, "end": 370.0},
                    {"title": "Chapter V", "start": 370.0, "end": 500.0},
                ],
            },
        }
        calls = []
        _patch_play(monkeypatch, book, PLAIN_STATE, {"id": "sess-ch", "currentTime": 0.0}, calls)

        result = await audiobookshelf.handle_audiobookshelf(
            AudiobookshelfRequest(action="play", book_id="book-roman", entity_id=ENTITY,
                                  user_context=_ctx(), chapter=5))

        assert result.status == "SUCCESS", result.message
        assert "Chapter V" in result.message
        seeks = [c for c in calls if c["service"] == "media_seek"]
        assert seeks[0]["data"] == {"seek_position": 370.0}

    async def test_a_book_without_chapter_information_says_so(self, monkeypatch):
        book = {"id": "book-bare",
                "media": {"metadata": {"title": "Bare"}, "duration": 60.0,
                          "tracks": [{"index": 1, "duration": 60.0}]}}
        calls = []
        _patch_play(monkeypatch, book, PLAIN_STATE, {"id": "sess-ch", "currentTime": 0.0}, calls)

        result = await audiobookshelf.handle_audiobookshelf(
            AudiobookshelfRequest(action="play", book_id="book-bare", entity_id=ENTITY,
                                  user_context=_ctx(), chapter=3))

        assert result.status == "FAILURE"
        assert "no chapter information" in result.message
        assert not [c for c in calls if c["service"] == "play_media"]


class TestChapterSchema:
    def test_chapter_must_be_at_least_one(self):
        with pytest.raises(ValidationError):
            AudiobookshelfRequest(action="play", book_id="b", entity_id=ENTITY,
                                  user_context=_ctx(), chapter=0)

    def test_chapter_is_optional(self):
        req = AudiobookshelfRequest(action="play", book_id="b", entity_id=ENTITY, user_context=_ctx())
        assert req.chapter is None
